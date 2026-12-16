import asyncio
from concurrent.futures import ThreadPoolExecutor
from sqlalchemy import event
import config

from store import Store
from telegram.utilits.es_sync import sync_worker
from telegram.utilits.monitor import monitor_worker
from telegram.utilits.metrics_server import metrics_worker
from telegram.utilits.metrics import metrics_flush_worker
from telegram.utilits.deepseek_worker import deepseek_worker
from telegram.utilits.contact_delivery import (
    initialize_contact_delivery,
    contact_delivery_worker,
)
from store.elastic.indexer import ensure_index
from utilits.city import refresh_legacy_centers
from telegram.utilits.audit import run_sync
from telegram.utilits.metrics_server import readiness


def _database_connect_timeout(dialect, connection_record, connection_args, connection_params):
    connection_params.setdefault("connect_timeout", 5)
    options = connection_params.get("options", "")
    connection_params["options"] = f"{options} -c statement_timeout=15000 -c lock_timeout=5000".strip()


def configure_database_timeouts(engine):
    if engine.dialect.name == "postgresql" and not event.contains(engine, "do_connect", _database_connect_timeout):
        event.listen(engine, "do_connect", _database_connect_timeout)


async def shutdown(bot, tasks, *, executor=None) -> None:
    """Гарантированная очистка при SIGTERM/SIGINT и обычном completions."""
    logger = config.logger
    readiness.stop()
    for task in tasks:
        task.cancel()
    for task in tasks:
        try:
            await task
        except asyncio.CancelledError:
            pass
        except Exception as exc:
            logger.warning(f"[main] Фоновая задача завершилась с ошибкой: {exc}")

    if getattr(bot, "dp", None) is not None:
        try:
            await bot.dp.fsm.close()
        except Exception as exc:
            logger.warning(f"[main] Не удалось закрыть FSM: {exc}")
    # Older workers still use plain to_thread: cancellation stops awaiting but
    # cannot stop their SQL. Drain the owned executor before disposing resources.
    # A separate closer thread avoids asking an executor to join itself.
    with ThreadPoolExecutor(max_workers=1) as closer:
        loop = asyncio.get_running_loop()
        if executor is not None:
            await loop.run_in_executor(closer, executor.shutdown, True)
        try:
            await loop.run_in_executor(closer, Store.metrics.flush)
        except Exception as exc:
            logger.warning(f"[main] Не удалось сбросить метрики: {exc}")
        try:
            await bot.bot.session.close()
        except Exception as exc:
            logger.warning(f"[main] Не удалось закрыть сессию Telegram: {exc}")
        await loop.run_in_executor(closer, Store.engine.dispose)


async def main():
    logger = config.logger
    # Bound concurrent blocking IO, including legacy to_thread callers.
    executor = ThreadPoolExecutor(max_workers=8)
    asyncio.get_running_loop().set_default_executor(executor)
    configure_database_timeouts(Store.engine)
    
    logger.info("[main] Initialization started...")
    
    # store
    logger.info("[main] Initializing the database...")
    store = Store
    for attempt in range(5):
        try:
            await run_sync(store.init_db)
            await run_sync(initialize_contact_delivery)
            break
        except Exception as exc:
            if attempt == 4:
                raise Exception(
                    f"[main] Error initializing the database: {exc}"
                ) from exc
            logger.warning(
                f"[main] БД недоступна (попытка {attempt + 1}/5): {exc}"
            )
            await asyncio.sleep(2 + attempt)
    # from scripts import seed_test_data
    # seed_test_data.seed()
    logger.info("[main] Database initialization completed")
        
    # Прогреваем индекс ES на старте, чтобы первый поиск пользователя не ждал ~2 сек
    try:
        await run_sync(ensure_index)
    except Exception as exc:
        logger.warning(f"[main] ES индекс пока недоступен: {exc}")

    # bot
    try:
        logger.info("[main] bot initializing...")
        from telegram.bot import DatingBot
        bot = DatingBot()
    except Exception as e:
        raise Exception(f"[main] Error initializing bot: {str(e)}") from e
    else:
        logger.info("[main] bot initializing completed")
        
    logger.info("[main] Initialization completed")
    
    worker = asyncio.create_task(sync_worker())
    monitor = asyncio.create_task(monitor_worker(bot.bot))
    metrics = asyncio.create_task(metrics_worker())
    metrics_flush = asyncio.create_task(metrics_flush_worker())
    deepseek = asyncio.create_task(deepseek_worker(bot.bot))
    from telegram.admin.handlers.reports import daily_reports
    reports = asyncio.create_task(daily_reports(bot.bot))
    cities = asyncio.create_task(refresh_legacy_centers())
    contacts = asyncio.create_task(contact_delivery_worker(bot.bot))
    tasks = (worker, monitor, metrics, metrics_flush, deepseek, reports, cities, contacts)
    for task in tasks:
        task.add_done_callback(readiness.worker_failed)
    try:
        await bot.start()
    finally:
        await shutdown(bot, tasks, executor=executor)

    logger.info("[main] END")
    
if __name__ == "__main__":
    asyncio.run(main())
