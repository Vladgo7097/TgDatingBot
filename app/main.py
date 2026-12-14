import asyncio
import config

from store import Store
from telegram.utilits.es_sync import sync_worker
from telegram.utilits.monitor import monitor_worker
from telegram.utilits.metrics_server import metrics_worker
from telegram.utilits.metrics import metrics_flush_worker
from telegram.utilits.deepseek_worker import deepseek_worker
from store.elastic.indexer import ensure_index
from utilits.city import refresh_legacy_centers

async def shutdown(bot, tasks) -> None:
    """Гарантированная очистка при SIGTERM/SIGINT и обычном completions."""
    logger = config.logger
    for task in tasks:
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
        except Exception as exc:
            logger.warning(f"[main] Фоновая задача завершилась с ошибкой: {exc}")

    try:
        await Store.metrics.flush()
    except Exception as exc:
        logger.warning(f"[main] Не удалось сбросить метрики: {exc}")
    try:
        await bot.bot.session.close()
    except Exception as exc:
        logger.warning(f"[main] Не удалось закрыть сессию Telegram: {exc}")
    Store.engine.dispose()


async def main():
    logger = config.logger
    
    logger.info("[main] Initialization started...")
    
    # store
    logger.info("[main] Initializing the database...")
    store = Store
    for attempt in range(5):
        try:
            await asyncio.to_thread(store.init_db)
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
        await asyncio.to_thread(ensure_index)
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
    try:
        await bot.start()
    finally:
        await shutdown(bot, (worker, monitor, metrics, metrics_flush, deepseek, reports, cities))

    logger.info("[main] END")
    
if __name__ == "__main__":
    asyncio.run(main())
