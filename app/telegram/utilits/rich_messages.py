"""Small aiogram adapter for Telegram Bot API 10.1+ Rich Messages.

aiogram's high-level method models may lag the Bot API. These lightweight
TelegramMethod models keep using aiogram's configured session, error handling,
proxy and multipart/JSON transport without introducing a second HTTP client.
"""
from typing import Any

from aiogram.methods.base import TelegramMethod
from aiogram.types import InlineKeyboardMarkup, Message


class SendRichMessage(TelegramMethod[Message]):
    __api_method__ = "sendRichMessage"
    __returning__ = Message

    chat_id: int | str
    rich_message: dict[str, Any]
    reply_markup: InlineKeyboardMarkup | None = None
    disable_notification: bool | None = None
    protect_content: bool | None = None


class EditRichMessageText(TelegramMethod[Message]):
    __api_method__ = "editMessageText"
    __returning__ = Message

    chat_id: int | str
    message_id: int
    rich_message: dict[str, Any]
    reply_markup: InlineKeyboardMarkup | None = None
