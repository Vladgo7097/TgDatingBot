"""Антиспам: счётчики в PostgreSQL, общие для всех инстансов бота."""

from __future__ import annotations

import time
from typing import Any

from aiogram import BaseMiddleware
from aiogram.types import CallbackQuery, Message

from store import Store
from telegram.utilits.audit import run_sync


class RateLimitMiddleware(BaseMiddleware):
    def __init__(self, limit: int = 25, window: float = 10.0):
        self.limit = limit
        self.window = window

    async def __call__(self, handler, event: Any, data: dict[str, Any]):
        # A successful payment has already been charged; it must reach the
        # idempotent payment handler even if the rate-limit database is down.
        if getattr(event, "successful_payment", None) is not None:
            return await handler(event, data)
        user_id = getattr(getattr(event, "from_user", None), "id", None)
        if user_id is None:
            return await handler(event, data)

        bucket = int(time.time() // self.window)
        count = await run_sync(Store.rate_limit.hit, user_id, bucket)
        if count > self.limit:
            warning = "Слишком много запросов. Подождите немного."
            try:
                if isinstance(event, CallbackQuery):
                    await event.answer(warning, show_alert=True)
                elif isinstance(event, Message):
                    await event.answer(warning)
            except Exception:
                pass
            return None

        return await handler(event, data)
