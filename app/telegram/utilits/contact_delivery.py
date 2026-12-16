"""Durable contact delivery. Import before Store.init_db; no callback performs DDL.

Telegram cannot deduplicate an accepted request after a lost response. Delivery is
at least once in that failure window; leases prevent concurrent ordinary retries.
"""
import asyncio
from datetime import datetime, timedelta
from uuid import uuid4

from sqlalchemy import BigInteger, DateTime, Integer, String, UniqueConstraint, and_, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Mapped, Session, aliased, mapped_column

from config import MATCH_MESSAGE_EFFECT_ID, logger
from store import Store
from store.analytics import observe
from store.models import BaseTable, BlockTable, MatchTable, PersistentBlockTable, UsersTable
from telegram.utilits.rich_match import reveal_keyboard, send_rich_match
from utilits.dt import utc_now

LEASE_SECONDS = 120
SEND_TIMEOUT = 45
RETRY_INTERVAL = 15


class ContactDeliveryTable(BaseTable):
    __tablename__ = "ContactDeliveries"
    __table_args__ = (UniqueConstraint("match_id", "recipient_id", name="uq_contact_recipient"),)

    # Deliberately no FK: deleting a profile must not fail on a delivery job.
    match_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    recipient_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    target_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    state: Mapped[str] = mapped_column(String(16), nullable=False, default="pending", index=True)
    lease_token: Mapped[str | None] = mapped_column(String(32))
    lease_until: Mapped[datetime | None] = mapped_column(DateTime)
    retry_at: Mapped[datetime | None] = mapped_column(DateTime)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)


class ContactDeliveryEpochTable(BaseTable):
    """One durable adoption timestamp; prevents replaying historical open matches."""
    __tablename__ = "ContactDeliveryEpoch"


def initialize_contact_delivery() -> datetime:
    """Call after init_db and before polling; also safe on every worker start."""
    with Session(Store.engine) as session:
        session.execute(insert(ContactDeliveryEpochTable).values(
            id=1, created_at=utc_now(),
        ).on_conflict_do_nothing(index_elements=["id"]))
        started_at = session.scalar(select(ContactDeliveryEpochTable.created_at).where(
            ContactDeliveryEpochTable.id == 1,
        ))
        session.commit()
    return started_at


def _current_pair(match_id: int):
    # Consent delivery must bypass the profile cache, including across workers.
    with Session(Store.engine) as session:
        match = session.get(MatchTable, match_id)
        if not match or not match.is_active:
            return None
        first = session.scalar(select(UsersTable).where(UsersTable.user_id == match.first_user_id))
        second = session.scalar(select(UsersTable).where(UsersTable.user_id == match.second_user_id))
        unblocked = session.scalar(select(and_(*_unblocked(match.first_user_id, match.second_user_id))))
    if not first or not second:
        return None
    if any(user.moderation_status != "approved" or not user.is_approved for user in (first, second)):
        return None
    if first.profile_version != match.first_version or second.profile_version != match.second_version:
        return None
    if not unblocked:
        return None
    if (first.is_anonymous or second.is_anonymous) and not (match.first_revealed and match.second_revealed):
        return None
    return match, first.user_id, second.user_id


def _enqueue(match_id: int) -> bool:
    pair = _current_pair(match_id)
    if pair is None:
        return False
    match, first, second = pair
    # Preserve legacy completed matches; never resend their contacts on startup.
    if match.contact_sent:
        return True
    with Session(Store.engine) as session:
        session.execute(insert(ContactDeliveryTable).values([
            dict(match_id=match_id, recipient_id=first, target_id=second, state="pending", attempts=0),
            dict(match_id=match_id, recipient_id=second, target_id=first, state="pending", attempts=0),
        ]).on_conflict_do_nothing(index_elements=["match_id", "recipient_id"]))
        session.commit()
    return True


def _claim(delivery_id: int, *, force_retry: bool = False) -> str | None:
    now = utc_now()
    token = uuid4().hex
    conditions = [
        ContactDeliveryTable.id == delivery_id,
        ContactDeliveryTable.state == "pending",
        or_(ContactDeliveryTable.lease_until.is_(None), ContactDeliveryTable.lease_until <= now),
    ]
    if not force_retry:
        conditions.append(or_(ContactDeliveryTable.retry_at.is_(None), ContactDeliveryTable.retry_at <= now))
    with Session(Store.engine) as session:
        claimed = session.execute(update(ContactDeliveryTable).where(*conditions).values(
            lease_token=token, lease_until=now + timedelta(seconds=LEASE_SECONDS),
            attempts=ContactDeliveryTable.attempts + 1,
        ).returning(ContactDeliveryTable.id)).scalar_one_or_none()
        session.commit()
    return token if claimed is not None else None


def _finish(delivery_id: int, token: str, state: str) -> None:
    with Session(Store.engine) as session:
        session.execute(update(ContactDeliveryTable).where(
            ContactDeliveryTable.id == delivery_id,
            ContactDeliveryTable.lease_token == token,
            ContactDeliveryTable.state == "pending",
        ).values(
            state=state, lease_token=None, lease_until=None,
            retry_at=utc_now() + timedelta(seconds=60) if state == "pending" else None,
        ))
        session.commit()


def _rows(match_id: int):
    with Session(Store.engine) as session:
        return session.scalars(select(ContactDeliveryTable).where(
            ContactDeliveryTable.match_id == match_id,
        ).order_by(ContactDeliveryTable.id)).all()


def _complete(match_id: int) -> bool:
    rows = _rows(match_id)
    if len(rows) != 2 or any(row.state != "sent" for row in rows):
        match = Store.match.get(match_id)
        return bool(match and match.contact_sent)
    with Session(Store.engine) as session:
        session.execute(update(MatchTable).where(MatchTable.id == match_id).values(contact_sent=True))
        session.commit()
    return True


async def _send_contact(bot, recipient_id: int, target_id: int, match_id: int) -> None:
    try:
        chat = await bot.get_chat(target_id)
        username = chat.username
    except Exception:
        username = None
    link = f"https://t.me/{username}" if username else f"tg://user?id={target_id}"
    # Recheck after get_chat: consent/profile/block may have changed while waiting.
    if await asyncio.to_thread(_current_pair, match_id) is None:
        raise _ObsoleteMatch
    try:
        await send_rich_match(bot, recipient_id, link)
    except Exception:
        if await asyncio.to_thread(_current_pair, match_id) is None:
            raise _ObsoleteMatch
        await bot.send_message(
            chat_id=recipient_id, text=f"У вас мэтч! Контакт собеседника: {link}",
            reply_markup=reveal_keyboard(match_id),
            message_effect_id=MATCH_MESSAGE_EFFECT_ID, protect_content=True,
        )


class _ObsoleteMatch(Exception):
    pass


async def deliver_match_contacts(bot, match_id: int, *, force_retry: bool = True) -> bool:
    """Queue and attempt each missing recipient; callbacks may bypass retry delay."""
    if not await asyncio.to_thread(_enqueue, match_id):
        # Jobs surviving deletion, moderation, or a block must never reveal data.
        for row in await asyncio.to_thread(_rows, match_id):
            token = await asyncio.to_thread(_claim, row.id, force_retry=force_retry)
            if token:
                await asyncio.to_thread(_finish, row.id, token, "cancelled")
        return False
    for row in await asyncio.to_thread(_rows, match_id):
        token = await asyncio.to_thread(_claim, row.id, force_retry=force_retry)
        if not token:
            continue
        try:
            async with asyncio.timeout(SEND_TIMEOUT):
                pair = await asyncio.to_thread(_current_pair, match_id)
                if pair is None or (row.recipient_id, row.target_id) not in ((pair[1], pair[2]), (pair[2], pair[1])):
                    raise _ObsoleteMatch
                await _send_contact(bot, row.recipient_id, row.target_id, match_id)
        except _ObsoleteMatch:
            await asyncio.to_thread(_finish, row.id, token, "cancelled")
        except Exception as exc:
            await asyncio.to_thread(_finish, row.id, token, "pending")
            logger.warning("[contacts] Delivery %s failed: %s", row.id, type(exc).__name__)
        else:
            # Commit each success before trying the second recipient.
            await asyncio.to_thread(_finish, row.id, token, "sent")
    completed = await asyncio.to_thread(_complete, match_id)
    pair = await asyncio.to_thread(_current_pair, match_id)
    if pair:
        match, first, second = pair
        if match.first_revealed and match.second_revealed:
            await observe("confirmed", first, peer_id=second, key=f"contact-match:{match_id}")
        await observe("contacts" if completed else "contact_error", first, peer_id=second,
                      key=f"contact-match:{match_id}")
    return completed


def _unblocked(first_id, second_id):
    return [~select(table.id).where(or_(
        and_(table.user_id == first_id, table.blocked_user_id == second_id),
        and_(table.user_id == second_id, table.blocked_user_id == first_id),
    )).exists() for table in (BlockTable, PersistentBlockTable)]


def pending_reveal_matches(user_id: int) -> list[int]:
    """Reopen consent/retry from the likes menu without revealing a participant."""
    first, second = aliased(UsersTable), aliased(UsersTable)
    with Session(Store.engine) as session:
        return list(session.scalars(select(MatchTable.id).join(
            first, first.user_id == MatchTable.first_user_id,
        ).join(second, second.user_id == MatchTable.second_user_id).where(
            or_(MatchTable.first_user_id == user_id, MatchTable.second_user_id == user_id),
            MatchTable.is_active.is_(True), MatchTable.contact_sent.is_(False),
            or_(first.is_anonymous.is_(True), second.is_anonymous.is_(True)),
            first.profile_version == MatchTable.first_version,
            second.profile_version == MatchTable.second_version,
            first.is_approved.is_(True), second.is_approved.is_(True),
            first.moderation_status == "approved", second.moderation_status == "approved",
            *_unblocked(first.user_id, second.user_id),
        ).order_by(MatchTable.id.desc()).limit(100)))


def _recover_unqueued() -> list[int]:
    """Recover a crash between creating/confirming a match and queueing delivery."""
    recovery_start = initialize_contact_delivery()
    first, second = aliased(UsersTable), aliased(UsersTable)
    with Session(Store.engine) as session:
        return list(session.scalars(select(MatchTable.id).join(
            first, first.user_id == MatchTable.first_user_id,
        ).join(second, second.user_id == MatchTable.second_user_id).where(
            MatchTable.is_active.is_(True), MatchTable.contact_sent.is_(False),
            MatchTable.created_at >= recovery_start,
            first.profile_version == MatchTable.first_version,
            second.profile_version == MatchTable.second_version,
            first.is_approved.is_(True), second.is_approved.is_(True),
            first.moderation_status == "approved", second.moderation_status == "approved",
            *_unblocked(first.user_id, second.user_id),
            or_(and_(first.is_anonymous.is_(False), second.is_anonymous.is_(False)),
                and_(MatchTable.first_revealed.is_(True), MatchTable.second_revealed.is_(True))),
            ~select(ContactDeliveryTable.id).where(ContactDeliveryTable.match_id == MatchTable.id).exists(),
        ).order_by(MatchTable.id).limit(100)))


def _due_matches() -> list[int]:
    now = utc_now()
    other = aliased(ContactDeliveryTable)
    # A crash after the second recipient's commit but before _complete must
    # still finalize the match, even though no pending recipient remains.
    finalization_due = and_(
        ContactDeliveryTable.state == "sent",
        select(MatchTable.id).where(
            MatchTable.id == ContactDeliveryTable.match_id,
            MatchTable.contact_sent.is_(False),
        ).exists(),
        ~select(other.id).where(
            other.match_id == ContactDeliveryTable.match_id, other.state != "sent",
        ).exists(),
    )
    with Session(Store.engine) as session:
        return list(session.scalars(select(ContactDeliveryTable.match_id).where(
            or_(and_(
                ContactDeliveryTable.state == "pending",
                or_(ContactDeliveryTable.lease_until.is_(None), ContactDeliveryTable.lease_until <= now),
                or_(ContactDeliveryTable.retry_at.is_(None), ContactDeliveryTable.retry_at <= now),
            ), finalization_due),
        ).distinct().order_by(ContactDeliveryTable.match_id).limit(100)))


async def contact_delivery_worker(bot) -> None:
    """Run as an application-owned background task; cancellation propagates."""
    while True:
        try:
            for match_id in await asyncio.to_thread(_recover_unqueued):
                await asyncio.to_thread(_enqueue, match_id)
            for match_id in await asyncio.to_thread(_due_matches):
                await deliver_match_contacts(bot, match_id, force_retry=False)
        except Exception as exc:
            logger.warning("[contacts] Retry worker failed: %s", type(exc).__name__)
        await asyncio.sleep(RETRY_INTERVAL)
