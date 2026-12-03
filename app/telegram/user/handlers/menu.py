from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import Message

from telegram.user.keyboards.main_menu import (
    LABEL_CREATE,
    LABEL_MATCHES,
    LABEL_PROFILE,
    LABEL_SEARCH,
    LABEL_SUBSCRIPTION,
    LABEL_SUPPORT,
)
from telegram.user.handlers.complaints import cb_complaint
from telegram.user.handlers.likes import cb_matches
from telegram.user.handlers.profile import cb_createprofile, cb_myprofile
from telegram.user.handlers.search import cb_search
from telegram.user.handlers.subscription import cb_subscription

router = Router()


class _MenuUpdate:
    """Адаптер, чтобы кнопки reply-меню вызывали те же хендлеры, что и inline-меню."""

    def __init__(self, message: Message):
        self.message = message
        self.bot = message.bot
        self.from_user = message.from_user
        self.data = ""

    async def answer(self, *args, **kwargs):
        return None


@router.message(F.text.in_({LABEL_SEARCH, "🔍 " + LABEL_SEARCH}))
async def menu_search(message: Message):
    await cb_search(_MenuUpdate(message))


@router.message(F.text.in_({LABEL_PROFILE, "👤 " + LABEL_PROFILE}))
async def menu_my_profile(message: Message, state: FSMContext):
    await cb_myprofile(_MenuUpdate(message), state)


@router.message(F.text.in_({LABEL_MATCHES, "❤️ " + LABEL_MATCHES}))
async def menu_matches(message: Message):
    await cb_matches(_MenuUpdate(message))


@router.message(F.text.in_({LABEL_SUBSCRIPTION, "💎 " + LABEL_SUBSCRIPTION}))
async def menu_subscription(message: Message):
    await cb_subscription(_MenuUpdate(message))


@router.message(F.text.in_({LABEL_SUPPORT, "💬 " + LABEL_SUPPORT}))
async def menu_support(message: Message, state: FSMContext):
    await cb_complaint(_MenuUpdate(message), state)


@router.message(F.text.in_({LABEL_CREATE, "👤 " + LABEL_CREATE}))
async def menu_create_profile(message: Message, state: FSMContext):
    await cb_createprofile(_MenuUpdate(message), state)
