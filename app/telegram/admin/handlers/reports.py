import asyncio
from datetime import datetime

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from sqlalchemy import delete, select, update
from sqlalchemy.dialects.postgresql import insert

import config
from store import Store
from store.analytics import KYIV
from store.models import ReportSubscription as Subscription
from telegram.admin.handlers.admins import _is_super_admin
from telegram.utilits.dashboard import screen


def subscription(user_id, action=None):
    with Store.engine.begin() as conn:
        if action == "subscribe":
            now = datetime.now(KYIV)
            conn.execute(insert(Subscription).values(
                user_id=user_id, last_report=now.date() if now.hour >= 9 else None,
            ).on_conflict_do_nothing())
        elif action == "unsubscribe":
            conn.execute(delete(Subscription).where(Subscription.user_id == user_id))
        return conn.scalar(select(Subscription.id).where(Subscription.user_id == user_id)) is not None


def claim_reports(day, engine=None):
    with (engine or Store.engine).begin() as conn:
        return list(conn.scalars(update(Subscription).where(
            Subscription.last_report.is_(None) | (Subscription.last_report < day)
        ).values(last_report=day).returning(Subscription.user_id)))


async def daily_reports(bot):
    while True:
        try:
            now = datetime.now(KYIV)
            if now.hour >= 9:
                for uid in await asyncio.to_thread(claim_reports, now.date()):
                    try:
                        if not await asyncio.to_thread(_is_super_admin, uid):
                            await asyncio.to_thread(subscription, uid, "unsubscribe")
                            continue
                        text, _ = await asyncio.to_thread(screen, "home", "yesterday", True)
                        await bot.send_message(uid, text, reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
                            InlineKeyboardButton(text="📊 Статистика", callback_data="admin:panel:stats")
                        ]]))
                    except Exception as exc:
                        config.logger.warning("[reports] send: %s", type(exc).__name__)
        except Exception as exc:
            config.logger.warning("[reports] schedule: %s", type(exc).__name__)
        await asyncio.sleep(60)
