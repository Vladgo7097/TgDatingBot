import re
from aiogram import F, Router
from store.analytics import observe
from aiogram.filters import CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    LinkPreviewOptions,
    Message,
    MessageEntity,
)

from config import (
    LEGAL_LINKS,
    LEGAL_TITLES,
    LEGAL_INTRO,
    LEGAL_ACCEPT_TEXT,
    LEGAL_ACCEPT_EMOJI,
)
import config
from store import Store
from telegram.user.keyboards.main_menu import main_menu, start_continue_keyboard

router = Router()


def mark_first_start(user_id: int, username: str | None = None, source=None) -> bool:
    """Count only the first /start per person, atomically with its metric."""
    return Store.start.mark_first(user_id, username, source)

OFFER_LINK = LEGAL_LINKS.get("offer", "")
DATA_POLICY_LINK = LEGAL_LINKS.get("data_policy", "")
MAILINGS_LINK = LEGAL_LINKS.get("mailings", "")
SOCIAL_PUBLICATION_LINK = LEGAL_LINKS.get("social", "")
SPECIAL_CATEGORIES_LINK = LEGAL_LINKS.get("special_categories", "")


def _custom_emoji_entity(emoji_id: str) -> list[MessageEntity] | None:
    """Первые два UTF-16 юнита текста — заглушка под кастомный эмодзи."""
    if not emoji_id:
        return None
    return [
        MessageEntity(
            type="custom_emoji",
            offset=0,
            length=2,
            custom_emoji_id=emoji_id,
        )
    ]


def _utf16_len(text: str) -> int:
    return sum(2 if ord(char) > 0xFFFF else 1 for char in text)


def _docs_content() -> tuple[str, list[MessageEntity]]:
    """Текст правил и entities: эмодзи, жирный заголовок и ссылки."""
    heading = "📋 Прежде чем начать"
    text = f"{heading}\n{LEGAL_INTRO}\n\n"
    entities = _custom_emoji_entity(config.DOCS_HEADING_EMOJI) or []
    entities.append(
        MessageEntity(
            type="bold",
            offset=_utf16_len("📋 "),
            length=_utf16_len("Прежде чем начать"),
        )
    )

    offset = _utf16_len(text)
    for key, url in LEGAL_LINKS.items():
        if not url:
            continue
        title = LEGAL_TITLES.get(key, key)
        entities.append(
            MessageEntity(
                type="text_link",
                offset=offset,
                length=_utf16_len(title),
                url=url,
            )
        )
        text += f"{title}\n"
        offset = _utf16_len(text)
    return text.rstrip("\n"), entities


def _docs_consents_text() -> str:
    return _docs_content()[0]


def _docs_consents_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text=LEGAL_ACCEPT_TEXT,
                    callback_data="user:start:docs:accept",
                    icon_custom_emoji_id=LEGAL_ACCEPT_EMOJI or None,
                )
            ]
        ]
    )


async def show_main_menu(callback: CallbackQuery) -> None:
    user = Store.user.get_by_user_id(callback.from_user.id)
    await callback.message.answer(
        "Выберите действие:",
        reply_markup=main_menu(user is not None, user.is_enabled if user else True),
    )


@router.message(CommandStart())
async def cmd_start(message: Message, state: FSMContext):
    campaign = re.fullmatch(r"/start(?:@\w+)?\s+ad_([A-Za-z0-9_-]{1,60})", getattr(message, "text", "") or "")
    mark_first_start(message.from_user.id, getattr(message.from_user, "username", None),
                     campaign.group(1) if campaign else None)
    # /start должен прервать незавершённый сценарий, иначе состояние анкеты
    # останется активным и перехватит следующие сообщения пользователя
    await state.clear()
    if Store.consent.has_any(message.from_user.id):
        user = Store.user.get_by_user_id(message.from_user.id)
        await message.answer(
            "Выберите действие:",
            reply_markup=main_menu(
                user is not None, user.is_enabled if user else True
            ),
        )
        return
    user = Store.user.get_by_user_id(message.from_user.id)
    if user:
        await message.answer(
            "Выберите действие:",
            reply_markup=main_menu(True, user.is_enabled if user else True),
        )
        return
    await message.bot.send_message(
        chat_id=message.chat.id,
        text="\n".join([
            "❤️ Добро пожаловать в «5 метров Знакомства»",
            "",
            "Нажми «Продолжить», чтобы начать.",
        ]),
        entities=_custom_emoji_entity(config.WELCOME_EMOJI),
        reply_markup=start_continue_keyboard(),
    )


@router.callback_query(F.data == "user:start:continue")
async def cb_start_continue(callback: CallbackQuery):
    await callback.answer()
    if Store.consent.has_any(callback.from_user.id):
        await show_main_menu(callback)
        return
    text, entities = _docs_content()
    await callback.message.answer(
        text,
        entities=entities,
        reply_markup=_docs_consents_keyboard(),
        link_preview_options=LinkPreviewOptions(is_disabled=True),
    )


@router.callback_query(F.data == "user:start:docs:accept")
async def cb_start_docs(callback: CallbackQuery):
    await callback.answer()
    for key, url in LEGAL_LINKS.items():
        if url:
            Store.consent.accept(callback.from_user.id, key)
    await observe("consent", callback.from_user.id, key=callback.id)
    await show_main_menu(callback)
