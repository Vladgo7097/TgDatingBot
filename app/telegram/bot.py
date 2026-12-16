import asyncio

from aiogram import Bot, Dispatcher
from aiogram.methods import GetUpdates
from aiogram.exceptions import TelegramForbiddenError
from aiogram.filters import ExceptionTypeFilter
from aiogram.types import ChatMemberUpdated, ErrorEvent, Update
from store.analytics import observe

from config import BOT_TOKEN
from telegram.storage import PostgresStorage
from telegram.commands import setup_commands
from telegram.user import setup_user_handlers
from telegram.admin.handlers import setup_admin_handlers
from telegram.middlewares.logging import UserActionLoggingMiddleware
from telegram.middlewares.rate_limit import RateLimitMiddleware
from telegram.utilits.metrics import track
from telegram.utilits.metrics_server import readiness


async def polling_readiness(make_request, bot, method):
    if not isinstance(method, GetUpdates):
        return await make_request(bot, method)
    try:
        result = await make_request(bot, method)
    except BaseException:
        readiness.stop()
        raise
    readiness.success()
    return result


async def on_forbidden(event: ErrorEvent) -> bool:
    """Forbidden responses are distinct from private chat membership changes."""
    if isinstance(event.exception, TelegramForbiddenError):
        track("bot_blocked", flush=True)
    return True


async def membership(event: ChatMemberUpdated, event_update: Update):
    if event.chat.type != "private":
        return
    before = event.old_chat_member.status == "kicked"
    after = event.new_chat_member.status == "kicked"
    if before != after:
        await observe("blocked" if after else "unblocked", None, key=event_update.update_id)


class DatingBot():
    def __init__(self):
        self.bot = Bot(token=BOT_TOKEN)
        storage = PostgresStorage()
        self.dp = Dispatcher(storage=storage, events_isolation=storage.create_isolation())
        self.bot.session.middleware(polling_readiness)
        self.dp.message.middleware(RateLimitMiddleware())
        self.dp.message.middleware(UserActionLoggingMiddleware())
        self.dp.callback_query.middleware(RateLimitMiddleware())
        self.dp.callback_query.middleware(UserActionLoggingMiddleware())
        self.dp.errors.register(on_forbidden, ExceptionTypeFilter(TelegramForbiddenError))
        self.dp.my_chat_member.register(membership)

        # Регистрируем пользовательские хендлеры
        user_router = setup_user_handlers()
        self.dp.include_router(user_router)
        
        # Регистрируем админские хендлеры (с фильтром)
        admin_router = setup_admin_handlers()
        self.dp.include_router(admin_router)
        
    async def start(self):
        readiness.reset()
        try:
            await self.bot.me()
            await setup_commands(self.bot, strict=True)
            polling = asyncio.create_task(self.dp.start_polling(
                self.bot, tasks_shutdown_timeout=30.0,
                tasks_concurrency_limit=64, close_bot_session=False,
            ))
            try:
                await asyncio.shield(polling)
            except asyncio.CancelledError:
                readiness.stop()
                if not polling.done():
                    await self.dp.stop_polling()
                await polling
                raise
        finally:
            readiness.stop()
    
    async def stop(self):
        readiness.stop()
        await self.dp.stop_polling()
