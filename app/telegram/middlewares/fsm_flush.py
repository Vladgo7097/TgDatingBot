"""Сбрасывает отложенные FSM-данные в БД после обработки каждого апдейта."""

from aiogram import BaseMiddleware


class FsmFlushMiddleware(BaseMiddleware):
    async def __call__(self, handler, event, data):
        try:
            return await handler(event, data)
        finally:
            context = data.get("fsm_context")
            if context is not None and hasattr(context.storage, "flush"):
                await context.storage.flush(context.key)
