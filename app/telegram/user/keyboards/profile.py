from aiogram.types import (
    InlineKeyboardMarkup,
    InlineKeyboardButton,
    KeyboardButton,
    ReplyKeyboardMarkup,
)

import config


def _sex_button(text: str, callback_data: str, key: str) -> InlineKeyboardButton:
    return InlineKeyboardButton(
        text=text,
        callback_data=callback_data,
        icon_custom_emoji_id=config.SEX_EMOJI.get(key),
    )


def sex_keyboard(prefix: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                _sex_button(
                    "Мужчина", f"user:createprofile:{prefix}:male", "male"
                ),
                _sex_button(
                    "Девушка", f"user:createprofile:{prefix}:female", "female"
                ),
            ]
        ]
    )


def city_keyboard() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [
                KeyboardButton(
                    text="Поделиться геопозицией",
                    request_location=True,
                    icon_custom_emoji_id=config.GEO_EMOJI or None,
                )
            ],
        ],
        resize_keyboard=True,
        one_time_keyboard=True,
    )


def city_confirmation(token: str, labels: list[str]) -> InlineKeyboardMarkup:
    rows = [[InlineKeyboardButton(
        text="✅ Да, всё верно" if len(labels) == 1 else label,
        callback_data=f"user:city:{token}:{index}",
    )] for index, label in enumerate(labels)]
    rows.append([InlineKeyboardButton(
        text="✏️ Указать другой город", callback_data=f"user:city:{token}:retry",
    )])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def find_sex_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                _sex_button(
                    "Мужчина", "user:createprofile:find_sex:male", "male"
                ),
                _sex_button(
                    "Женщина", "user:createprofile:find_sex:female", "female"
                ),
                _sex_button(
                    "Не важно", "user:createprofile:find_sex:any", "any"
                ),
            ]
        ]
    )


def anon_terms_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="Принял, продолжить",
                    callback_data="user:createprofile:anon_accept",
                    icon_custom_emoji_id=config.ANON_TERMS_EMOJI.get("accept"),
                )
            ],
            [
                InlineKeyboardButton(
                    text="Отмена, создать обычную анкету",
                    callback_data="user:createprofile:anon_cancel",
                    icon_custom_emoji_id=config.ANON_TERMS_EMOJI.get("cancel"),
                )
            ],
        ]
    )


def media_done_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="Готово", callback_data="user:createprofile:media:done",
                    icon_custom_emoji_id=config.FLOW_EMOJI.get("done") or None,
                )
            ]
        ]
    )


def publish_type_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="Открыто (с фото)", callback_data="user:createprofile:publish:open",
                    icon_custom_emoji_id=config.FLOW_EMOJI.get("publish_open") or None,
                ),
                InlineKeyboardButton(
                    text="Анонимно", callback_data="user:createprofile:publish:anonymous",
                    icon_custom_emoji_id=config.FLOW_EMOJI.get("publish_anonymous") or None,
                ),
            ]
        ]
    )


def anonymous_payment_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="Оплатить", pay=True
                ),
            ],
            [
                InlineKeyboardButton(
                    text="Назад", callback_data="user:createprofile:publish:back"
                )
            ],
        ]
    )


def family_status_keyboard(sex: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="Был в браке" if sex else "Была в браке",
                    callback_data="user:createprofile:family:married",
                    icon_custom_emoji_id=config.FAMILY_EMOJI.get("married") or None,
                ),
                InlineKeyboardButton(
                    text="Брака не было", callback_data="user:createprofile:family:nevermarried",
                    icon_custom_emoji_id=config.FAMILY_EMOJI.get("nevermarried") or None,
                ),
            ],
            [
                InlineKeyboardButton(
                    text="Есть дети", callback_data="user:createprofile:family:havechildren",
                    icon_custom_emoji_id=config.FAMILY_EMOJI.get("havechildren") or None,
                ),
                InlineKeyboardButton(
                    text="Нет детей", callback_data="user:createprofile:family:havenochildren",
                    icon_custom_emoji_id=config.FAMILY_EMOJI.get("havenochildren") or None,
                ),
            ],
        ]
    )
