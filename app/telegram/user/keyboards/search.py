from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton

import config
from config import PROFILE_ACTION_EMOJI


def limit_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="Подписка", callback_data="user:main_menu:paysub",
                    icon_custom_emoji_id=config.FLOW_EMOJI.get("subscription") or None,
                )
            ],
        ]
    )


def search_keyboard(target_user_id: int, impression_id: str | None = None, *, expanded=False) -> InlineKeyboardMarkup:
    suffix = f":{impression_id}" if impression_id else ""
    if expanded:
        suffix += ':wide'
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="Лайк", callback_data=f"user:search:like:{target_user_id}{suffix}",
                    icon_custom_emoji_id=PROFILE_ACTION_EMOJI.get("like") or None,
                ),
                InlineKeyboardButton(
                    text="Дизлайк", callback_data=f"user:search:dislike:{target_user_id}{suffix}",
                    icon_custom_emoji_id=PROFILE_ACTION_EMOJI.get("dislike") or None,
                ),
            ],
            [
                InlineKeyboardButton(
                    text="Пожаловаться", callback_data=f"user:complaint:profile:{target_user_id}",
                    icon_custom_emoji_id=PROFILE_ACTION_EMOJI.get("complaint") or None,
                )
            ],
            [
                InlineKeyboardButton(
                    text="Заблокировать", callback_data=f"user:block:{target_user_id}",
                    icon_custom_emoji_id=PROFILE_ACTION_EMOJI.get("block") or None,
                )
            ],
        ]
    )
