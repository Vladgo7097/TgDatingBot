"""UTC event times, Kyiv reporting days. No message text or Telegram handles."""
import asyncio
from datetime import timezone
from zoneinfo import ZoneInfo

from sqlalchemy import delete, func, update
from sqlalchemy.dialects.postgresql import insert

from store.models import AnalyticsEvent as Event, DailyActivity, ReportSubscription
from utilits.dt import utc_now

KYIV = ZoneInfo("Europe/Kyiv")


def record(conn, kind, user_id=None, *, peer_id=None, key=None, amount=0, source=None):
    """Write in the same transaction as the corresponding business operation."""
    stmt = insert(Event).values(
        kind=kind, user_id=user_id, peer_id=peer_id, created_at=utc_now(),
        event_key=f"{kind}:{key}" if key is not None else None,
        amount=amount, source=source,
    ).on_conflict_do_nothing(index_elements=[Event.event_key])
    conn.execute(stmt)


def forget(conn, user_id):
    # Keep anonymous event totals, including both sides of a pair only once.
    conn.execute(update(Event).where(Event.user_id == user_id).values(user_id=None))
    conn.execute(update(Event).where(Event.peer_id == user_id).values(peer_id=None))
    conn.execute(delete(DailyActivity).where(DailyActivity.user_id == user_id))
    conn.execute(delete(ReportSubscription).where(ReportSubscription.user_id == user_id))


def touch(conn, user_id, now):
    day = now.replace(tzinfo=timezone.utc).astimezone(KYIV).date()
    stmt = insert(DailyActivity).values(
        user_id=user_id, day=day, created_at=now, last_activity=now,
    )
    conn.execute(stmt.on_conflict_do_update(
        index_elements=[DailyActivity.user_id, DailyActivity.day],
        set_={"last_activity": func.greatest(DailyActivity.last_activity, now),
              "created_at": func.least(DailyActivity.created_at, now)},
    ))


async def observe(kind, user_id, **fields):
    """Telegram actions have already happened. A stats outage must not undo them."""
    from store import Store
    import config

    def write():
        with Store.engine.begin() as conn:
            record(conn, kind, user_id, **fields)

    try:
        await asyncio.to_thread(write)
    except Exception as exc:
        config.logger.warning("[analytics] %s: %s", kind, type(exc).__name__)
