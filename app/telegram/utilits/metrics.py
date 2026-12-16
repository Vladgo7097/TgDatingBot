"""Простейшие счётчики событий в PostgreSQL."""

import asyncio

import config
from store import Store
from telegram.utilits.log_limiter import warn_limited
from telegram.utilits.audit import run_sync


def track(name: str, amount: int = 1, flush: bool = False) -> None:
    try:
        Store.metrics.increment(name, amount)
        # Async callers are flushed by the tracked periodic worker. Keep the
        # synchronous API for handlers without doing SQL on the event loop.
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            in_event_loop = False
        else:
            in_event_loop = True
        if flush and not in_event_loop:
            Store.metrics.flush()
    except Exception as exc:
        warn_limited(config.logger, f"metrics:{name}", f"[metrics] Не удалось записать {name}: {exc}")


async def metrics_flush_worker() -> None:
    """Сброс накопленных счётчиков в БД раз в 10 секунд."""
    while True:
        try:
            await run_sync(Store.metrics.flush)
        except Exception as exc:
            warn_limited(config.logger, "metrics:flush", f"[metrics] Не удалось сбросить счётчики: {exc}")
        await asyncio.sleep(10)
