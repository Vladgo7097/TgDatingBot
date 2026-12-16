from __future__ import annotations

from aiogram import BaseMiddleware
from aiogram.types import CallbackQuery, Message

import config
from store import Store
from telegram.utilits.audit import run_sync


class UserActionLoggingMiddleware(BaseMiddleware):
    """Техническое логирование без текста сообщений и персональных данных."""

    async def __call__(self, handler, event, data):
        from_user = getattr(event, "from_user", None)
        user_id = getattr(from_user, "id", None)
        if user_id is not None:
            try:
                await run_sync(Store.start.record_activity, user_id, getattr(from_user, "username", None))
            except Exception:
                config.logger.exception("Не удалось записать активность участника")

        if isinstance(event, Message):
            event_type = "message"
            content_type = event.content_type
        elif isinstance(event, CallbackQuery):
            event_type = "callback"
            content_type = None
        else:
            event_type = type(event).__name__
            content_type = None

        status = "ok"
        try:
            return await handler(event, data)
        except Exception as exc:
            status = f"error:{type(exc).__name__}"
            raise
        finally:
            config.logger.info(
                "[user_action] user_id=%s event=%s content_type=%s status=%s",
                user_id,
                event_type,
                content_type,
                status,
            )
