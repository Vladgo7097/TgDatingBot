import asyncio

from aiogram import Bot, Dispatcher
from aiogram.exceptions import TelegramForbiddenError

from config import BOT_TOKEN
from telegram.storage import PostgresStorage
from telegram.commands import setup_commands
from telegram.user import setup_user_handlers
from telegram.admin.handlers import setup_admin_handlers
from telegram.middlewares.logging import UserActionLoggingMiddleware
from telegram.middlewares.rate_limit import RateLimitMiddleware
from store import Store
from telegram.utilits.metrics import track
import config


async def on_forbidden(update, error) -> bool:
    """Record every Telegram Forbidden response as an anonymous 403 event."""
    if isinstance(error, TelegramForbiddenError):
        try:
            await asyncio.to_thread(Store.forbidden_event.record)
        except Exception as exc:
            config.logger.error(f"[stats] Не удалось записать Telegram 403: {exc}")
            # Keep the lifetime counter in memory; the metrics worker can flush it later.
            track("bot_blocked")
    return True


class DatingBot():
    def __init__(self):
        self.bot = Bot(token=BOT_TOKEN)
        self.dp = Dispatcher(storage=PostgresStorage())
        self.dp.message.middleware(RateLimitMiddleware())
        self.dp.message.middleware(UserActionLoggingMiddleware())
        self.dp.callback_query.middleware(RateLimitMiddleware())
        self.dp.callback_query.middleware(UserActionLoggingMiddleware())
        self.dp.errors.register(on_forbidden)

        # Регистрируем пользовательские хендлеры
        user_router = setup_user_handlers()
        self.dp.include_router(user_router)
        
        # Регистрируем админские хендлеры (с фильтром)
        admin_router = setup_admin_handlers()
        self.dp.include_router(admin_router)
        
    async def start(self):
        await setup_commands(self.bot)
        await self.dp.start_polling(self.bot)
    
    async def stop(self):
        await self.dp.stop_polling(self.bot)
