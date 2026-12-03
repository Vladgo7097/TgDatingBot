"""Rich Message экрана подписки (Bot API 10.3): кнопки тарифов + свёрнутый список возможностей."""

import math

from aiogram import Bot
from aiogram.types import (
    InlineKeyboardMarkup,
    InputRichBlockDetails,
    InputRichBlockDivider,
    InputRichBlockParagraph,
    InputRichBlockSectionHeading,
    InputRichMessage,
)

import config
from telegram.utilits.custom_emoji import decode_segments
from utilits.dt import utc_now

FEATURES = [
    ("unlimited", "Анкеты и лайки без дневного лимита", "✨"),
    ("viewers", "Кто смотрел вашу анкету", "👀"),
    ("badge", "Бейдж подписчика в анкете", "⭐"),
    ("priority", "Приоритет в ленте просмотра", "💞"),
    ("more_likes", "Больше лайков — больше знакомств", "⚡"),
]


def _marked(key: str, text: str, fallback: str):
    emoji_id = config.SUBSCRIPTION_FEATURE_EMOJI.get(key)
    if not emoji_id:
        return f"{fallback} {text}"
    return decode_segments(f"⟦ce:{emoji_id}:{fallback}⟧ {text}")


def build_subscription_card(user) -> InputRichMessage:
    now = utc_now()
    expires = getattr(user, "expire_subscription_date", None)
    if expires and expires > now:
        days = max(0, math.ceil((expires - now).total_seconds() / 86400))
        status = f"Подписка активна ещё {days} дн. (до {expires:%d.%m.%Y})"
    else:
        status = "Подписка не активна — откройте один из тарифов ниже"

    return InputRichMessage(
        blocks=[
            InputRichBlockSectionHeading(
                text=_marked("heading", "5 метров Знакомства — Premium", "✨"),
                size=2,
            ),
            InputRichBlockParagraph(text=status),
            InputRichBlockDetails(
                summary="Что даёт подписка",
                blocks=[
                    InputRichBlockParagraph(text=_marked(key, text, fallback))
                    for key, text, fallback in FEATURES
                ],
            ),
            InputRichBlockDivider(),
            InputRichBlockParagraph(text="Выберите тариф и способ оплаты:"),
        ]
    )


async def send_subscription_card(
    bot: Bot,
    chat_id: int,
    user,
    reply_markup: InlineKeyboardMarkup | None = None,
) -> None:
    await bot.send_rich_message(
        chat_id=chat_id,
        rich_message=build_subscription_card(user),
        reply_markup=reply_markup,
        protect_content=True,
    )
