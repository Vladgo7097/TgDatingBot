"""Уведомления администраторам."""

import asyncio

from aiogram import Bot
from aiogram.types import InlineKeyboardMarkup

import config
from config import LIST_ADMIN_USER_ID
from store import Store
from telegram.utilits.tg_safe import safe_send
from telegram.utilits.audit import run_sync


async def notify_admins(
    bot: Bot, text: str, reply_markup: InlineKeyboardMarkup | None = None
) -> None:
    ids = (
        list(LIST_ADMIN_USER_ID)
        if isinstance(LIST_ADMIN_USER_ID, list)
        else [LIST_ADMIN_USER_ID]
    )
    admins = await run_sync(Store.admin.list, limit=10000)
    ids.extend(admin.user_id for admin in admins)
    admin_ids = dict.fromkeys(int(value) for value in ids)
    results = await asyncio.gather(
        *(
            safe_send(bot.send_message, admin_id, text, reply_markup=reply_markup)
            for admin_id in admin_ids
        ),
        return_exceptions=True,
    )
    for result in results:
        if isinstance(result, Exception):
            config.logger.warning(f"[alerts] Не удалось отправить алерт: {result}")
