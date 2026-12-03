from aiogram.types import (
    InlineKeyboardMarkup,
    InlineKeyboardButton,
    KeyboardButton,
    ReplyKeyboardMarkup,
)

import config

LABEL_SEARCH = "Смотреть анкеты"
LABEL_PROFILE = "Моя анкета"
LABEL_MATCHES = "Мои мэтчи"
LABEL_SUBSCRIPTION = "Подписка"
LABEL_SUPPORT = "Поддержка"
LABEL_CREATE = "Создать анкету"
LABEL_ABOUT = "О боте"

MENU_EMOJI = getattr(config, "MENU_EMOJI", {})


def _icon(key: str) -> str | None:
    return MENU_EMOJI.get(key) or None


def _label(key: str, emoji: str, text: str) -> str:
    # Если кастомной иконки нет — оставляем обычный эмодзи в тексте
    return text if _icon(key) else f"{emoji} {text}"


def _button(key: str, emoji: str, text: str) -> KeyboardButton:
    return KeyboardButton(
        text=_label(key, emoji, text),
        icon_custom_emoji_id=_icon(key),
    )


def main_menu(is_created: bool = False, is_enabled: bool = True) -> ReplyKeyboardMarkup:
    if is_created:
        keyboard = [
            [_button("search", "🔍", LABEL_SEARCH)],
            [
                _button("profile", "👤", LABEL_PROFILE),
                _button("matches", "❤️", LABEL_MATCHES),
            ],
            [
                _button("subscription", "💎", LABEL_SUBSCRIPTION),
                _button("support", "💬", LABEL_SUPPORT),
            ],
            [_button("about", "ℹ️", LABEL_ABOUT)],
        ]
    else:
        keyboard = [[_button("create", "👤", LABEL_CREATE)]]

    return ReplyKeyboardMarkup(
        keyboard=keyboard,
        resize_keyboard=True,
        is_persistent=True,
        input_field_placeholder="Выберите действие",
    )


def start_continue_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="Продолжить", callback_data="user:start:continue",
                    icon_custom_emoji_id=config.FLOW_EMOJI.get("continue") or None,
                )
            ]
        ]
    )


def start_data_consent_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="✅ Согласен(а) — продолжить",
                    callback_data="user:start:data_consent",
                )
            ]
        ]
    )


def start_notifications_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="🔔 Да, хочу", callback_data="user:start:notifications:yes"
                )
            ],
            [
                InlineKeyboardButton(
                    text="➡️ Пропустить", callback_data="user:start:notifications:skip"
                )
            ],
        ]
    )


def start_social_publish_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="✅ Согласен(а) — продолжить",
                    callback_data="user:start:social_publish",
                )
            ]
        ]
    )


def start_verification_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="✅ Согласен(а)", callback_data="user:start:verification:agree"
                )
            ],
            [
                InlineKeyboardButton(
                    text="❌ Отмена", callback_data="user:start:verification:cancel"
                )
            ],
        ]
    )
