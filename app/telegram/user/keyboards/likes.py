from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton

from config import PROFILE_ACTION_EMOJI


def likes_queue_keyboard(target_user_id: int, impression_id: str | None = None) -> InlineKeyboardMarkup:
    suffix = f":{impression_id}" if impression_id else ""
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="Лайк", callback_data=f"user:likes:like:{target_user_id}{suffix}",
                    icon_custom_emoji_id=PROFILE_ACTION_EMOJI.get("like") or None,
                ),
                InlineKeyboardButton(
                    text="Дизлайк", callback_data=f"user:likes:dislike:{target_user_id}{suffix}",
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
            ]
        ]
    )
