"""Простейшие счётчики событий в PostgreSQL."""

import asyncio

import config
from store import Store
from telegram.utilits.log_limiter import warn_limited


def track(name: str, amount: int = 1, flush: bool = False) -> None:
    try:
        Store.metrics.increment(name, amount)
        if flush:
            Store.metrics.flush()
    except Exception as exc:
        warn_limited(config.logger, f"metrics:{name}", f"[metrics] Не удалось записать {name}: {exc}")


async def metrics_flush_worker() -> None:
    """Сброс накопленных счётчиков в БД раз в 10 секунд."""
    while True:
        try:
            await asyncio.to_thread(Store.metrics.flush)
        except Exception as exc:
            warn_limited(config.logger, "metrics:flush", f"[metrics] Не удалось сбросить счётчики: {exc}")
        await asyncio.sleep(10)
