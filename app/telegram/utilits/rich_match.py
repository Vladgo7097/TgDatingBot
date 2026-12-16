from aiogram import Bot
from aiogram.types import (
    InputRichBlockButtons,
    InputRichBlockParagraph,
    InputRichBlockSectionHeading,
    InputRichMessage,
    RichMessageButton,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
)

from config import MATCH_MESSAGE_EFFECT_ID


def reveal_keyboard(match_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(
            text="Подтвердить / проверить доставку контакта",
            callback_data=f"user:match:reveal:{match_id}",
        )
    ]])


async def send_rich_match(
    bot: Bot,
    chat_id: int,
    contact_link: str | None = None,
    match_id: int | None = None,
    awaiting_reveal: bool = False,
) -> None:
    """Карточка мэтча. Для анонимных — кнопка подтверждения раскрытия контакта."""
    if awaiting_reveal:
        paragraph = (
            "Контакт откроется, когда оба участника подтвердят согласие."
        )
        button = RichMessageButton(
            text="Подтвердить раскрытие контакта",
            callback_data=f"user:match:reveal:{match_id}",
            style="primary",
        )
    else:
        paragraph = "Вы оба лайкнули друг друга. Самое время познакомиться!"
        button = RichMessageButton(
            text="Написать",
            url=contact_link or "",
            style="primary",
        )

    card = InputRichMessage(
        blocks=[
            InputRichBlockSectionHeading(text="У вас мэтч! 🎉", size=2),
            InputRichBlockParagraph(text=paragraph),
            InputRichBlockButtons(buttons=[button]),
        ]
    )
    await bot.send_rich_message(
        chat_id=chat_id,
        rich_message=card,
        message_effect_id=MATCH_MESSAGE_EFFECT_ID,
        protect_content=True,
    )
