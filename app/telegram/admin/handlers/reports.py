import asyncio
from datetime import datetime, timedelta

from aiogram.exceptions import TelegramForbiddenError, TelegramRetryAfter
from sqlalchemy import delete, select, update
from sqlalchemy.dialects.postgresql import insert

import config
from store import Store
from store.analytics import KYIV
from store.models import ReportSubscription as Subscription
from telegram.admin.handlers.admins import _is_super_admin
from telegram.utilits.rich_dashboard import show_dashboard
from utilits.dt import utc_now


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


def claim_reports(day, engine=None, now=None):
    # Lease each delivery so a crash before Telegram accepts it is recoverable.
    now = now or utc_now()
    retry_at = now + timedelta(minutes=5)
    with (engine or Store.engine).begin() as conn:
        return conn.execute(update(Subscription).where(
            Subscription.last_report.is_(None) | (Subscription.last_report < day),
            Subscription.retry_at.is_(None) | (Subscription.retry_at <= now),
        ).values(retry_at=retry_at).returning(
            Subscription.id, Subscription.user_id, Subscription.retry_at
        )).all()


def finish_report(claim, day, engine=None, *, retry_at=None):
    values = {'retry_at': retry_at}
    if retry_at is None:
        values['last_report'] = day
    with (engine or Store.engine).begin() as conn:
        conn.execute(update(Subscription).where(
            Subscription.id == claim.id, Subscription.retry_at == claim.retry_at,
        ).values(**values))


async def send_report(bot, claim, day):
    uid = claim.user_id
    if not await asyncio.to_thread(_is_super_admin, uid):
        await asyncio.to_thread(subscription, uid, 'unsubscribe')
        return
    try:
        await show_dashboard(bot, uid, 'home', 'yesterday', owner=True, daily=True)
    except TelegramRetryAfter as exc:
        retry = utc_now() + timedelta(seconds=exc.retry_after + 1)
        await asyncio.to_thread(finish_report, claim, day, retry_at=retry)
    except TelegramForbiddenError:
        await asyncio.to_thread(finish_report, claim, day, retry_at=utc_now() + timedelta(days=1))
    else:
        await asyncio.to_thread(finish_report, claim, day)


async def daily_reports(bot):
    while True:
        try:
            now = datetime.now(KYIV)
            if now.hour >= 9:
                for claim in await asyncio.to_thread(claim_reports, now.date()):
                    try:
                        await send_report(bot, claim, now.date())
                    except Exception as exc:
                        config.logger.warning("[reports] send: %s", type(exc).__name__)
        except Exception as exc:
            config.logger.warning("[reports] schedule: %s", type(exc).__name__)
        await asyncio.sleep(60)
