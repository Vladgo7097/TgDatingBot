from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton

import config

_PROFILE_EMOJI = getattr(config, "PROFILE_MENU_EMOJI", {})


def _button(
    text: str, callback_data: str, key: str, fallback: str = ""
) -> InlineKeyboardButton:
    icon = _PROFILE_EMOJI.get(key)
    return InlineKeyboardButton(
        text=text if icon else f"{fallback}{text}",
        callback_data=callback_data,
        icon_custom_emoji_id=icon,
    )


def profile_menu(is_enabled: bool) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                _button("Назад", "user:profile_menu:back", "back"),
                _button("Изменить", "user:profile_menu:edit", "edit"),
            ],
            [
                _button(
                    "Отключить анкету" if is_enabled else "Включить анкету",
                    "user:profile_menu:disable",
                    "disable" if is_enabled else "enable",
                )
            ],
            [
                _button(
                    "Удалить анкету",
                    "user:profile_menu:delete",
                    "delete",
                    fallback="🗑 ",
                )
            ],
        ]
    )


def profile_edit_menu() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                _button("Фото", "user:profile_edit:photo", "photo"),
                _button("Имя", "user:profile_edit:name", "name"),
            ],
            [
                _button("Возраст", "user:profile_edit:age", "age"),
                _button("Пол", "user:profile_edit:sex", "sex"),
            ],
            [
                _button("Город", "user:profile_edit:city", "city"),
                _button("Кого ищу", "user:profile_edit:find_sex", "find_sex"),
            ],
            [
                InlineKeyboardButton(
                    text="Сменить тип анкеты",
                    callback_data="user:profile_edit:publish_type",
                    icon_custom_emoji_id=config.FLOW_EMOJI.get("publish_type") or None,
                )
            ],
            [
                _button(
                    "Сфера деятельности", "user:profile_edit:q1", "q1"
                ),
                _button(
                    "Увлечения и хобби", "user:profile_edit:q2", "q2"
                ),
            ],
            [
                _button(
                    "Какого партнера хочется встретить",
                    "user:profile_edit:q3",
                    "q3",
                ),
                _button(
                    "Семейное положение", "user:profile_edit:q4", "q4"
                ),
            ],
            [
                _button(
                    "Заполнить заново", "user:profile_edit:reset", "reset"
                ),
            ],
            [
                _button(
                    "Кто смотрел",
                    "user:profile_menu:viewers",
                    "viewers",
                    fallback="👀 ",
                ),
            ],
            [
                _button(
                    "Моя статистика",
                    "user:profile_menu:stats",
                    "stats",
                    fallback="📊 ",
                ),
            ],
            [
                _button(
                    "Удалить анкету",
                    "user:profile_menu:delete",
                    "delete",
                    fallback="🗑 ",
                ),
            ],
            [
                _button("Назад", "user:profile_edit:back", "back"),
            ],
        ]
    )


def reset_confirm_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="Да, заполнить заново",
                    callback_data="user:profile_edit:reset_confirm",
                    icon_custom_emoji_id=config.FLOW_EMOJI.get("reset_confirm") or None,
                )
            ],
            [
                InlineKeyboardButton(
                    text="Отмена", callback_data="user:profile_edit:reset_cancel",
                    icon_custom_emoji_id=config.FLOW_EMOJI.get("reset_cancel") or None,
                )
            ],
        ]
    )


def delete_confirm_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="Да, удалить",
                    callback_data="user:profile_menu:delete_confirm",
                    icon_custom_emoji_id=config.FLOW_EMOJI.get("delete_confirm") or None,
                )
            ],
            [
                InlineKeyboardButton(
                    text="Отмена", callback_data="user:profile_menu:delete_cancel",
                    icon_custom_emoji_id=config.FLOW_EMOJI.get("delete_cancel") or None,
                )
            ],
        ]
    )
