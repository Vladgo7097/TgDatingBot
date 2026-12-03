from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton

import config


def _buy_button(text: str, callback_data: str) -> InlineKeyboardButton:
    return InlineKeyboardButton(
        text=text,
        callback_data=callback_data,
        icon_custom_emoji_id=config.SUBSCRIPTION_BUY_EMOJI or None,
    )


def subscription_keyboard(
    price_3_stars: int,
    price_7_stars: int,
    price_30_stars: int,
) -> InlineKeyboardMarkup:
    keyboard = [
        [_buy_button(f"3 дня — {price_3_stars}", "user:subscription:buy:3")],
        [_buy_button(f"7 дней — {price_7_stars}", "user:subscription:buy:7")],
        [_buy_button(f"30 дней — {price_30_stars}", "user:subscription:buy:30")],
        [
            _buy_button(
                f"30 дней с автопродлением — {price_30_stars}",
                "user:subscription:auto",
            )
        ],
    ]
    return InlineKeyboardMarkup(inline_keyboard=keyboard)
