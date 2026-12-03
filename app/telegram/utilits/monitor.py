"""Фоновый мониторинг: очередь модерации, ошибки outbox."""

import asyncio
import time
from datetime import timedelta

from aiogram import Bot

import config
from store import Store
from telegram.utilits.alerts import notify_admins
from telegram.utilits.log_limiter import warn_limited
from utilits.dt import utc_now

_ALERT_INTERVAL = 3600


async def monitor_worker(bot: Bot) -> None:
    while True:
        try:
            pending, failed = await asyncio.to_thread(
                lambda: (
                    Store.user.count(moderation_status="pending"),
                    Store.outbox.count(status="failed"),
                )
            )

            # Чистим старые окна антиспама раз в 5 минут
            await asyncio.to_thread(
                Store.rate_limit.cleanup,
                int(time.time() // 10) - 1000,
                utc_now() - timedelta(hours=1),
            )

            now = int(time.time())
            if pending >= 5 and await asyncio.to_thread(
                Store.metrics.claim_alert, "alert_moderation", now, _ALERT_INTERVAL
            ):
                await notify_admins(bot, f"⚠️ В очереди модерации {pending} анкет")

            if failed >= 3 and await asyncio.to_thread(
                Store.metrics.claim_alert, "alert_outbox", now, _ALERT_INTERVAL
            ):
                await notify_admins(bot, f"⚠️ Ошибок синхронизации Elasticsearch: {failed}")
        except Exception as exc:
            warn_limited(config.logger, "monitor", f"[monitor] Ошибка мониторинга: {exc}")
        await asyncio.sleep(300)
