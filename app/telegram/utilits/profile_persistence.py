"""Profile mutations sharing one SQL transaction, including the search outbox."""

import json

from sqlalchemy import delete, select, text, update
from sqlalchemy.orm import Session

from store import Store
from store.analytics import forget, record
from store.models import (
    AdminTable, AnonAccessTable, BlockTable, ComplaintTable, FsmStateTable,
    MatchTable, MediaTable, OutboxTable, SwipeTable, UsersTable,
    ViewTable,
)
from utilits.dt import utc_now


class AnonymousAccessRequired(ValueError):
    """The requested anonymous publication has no current paid entitlement."""


def _invalidate(user_id: int, row_id: int | None) -> None:
    # Direct SQL bypasses the CRUD repositories; invalidate only after commit.
    Store.user._invalidate_user(user_id, row_id)
    Store.media._cache.pop(user_id, None)


def save_profile(
    user_id: int, fields: dict, *, media_paths: list[str] | None = None,
    publish: bool = False, require_existing: bool = False,
    update_media: bool = True,
):
    """Return the detached profile and obsolete files, only after a successful commit.

    None keeps existing media; a list replaces the complete set. The caller owns
    prepared files until this function returns, and removes obsolete files later.
    """
    old_paths: list[str] = []
    with Session(Store.engine, expire_on_commit=False) as session, session.begin():
        # Serialize with Stars application even while there is no Users row yet.
        session.execute(text("SELECT pg_advisory_xact_lock(:user_id)"), {"user_id": user_id})
        user = session.scalar(
            select(UsersTable).where(UsersTable.user_id == user_id).with_for_update()
        )
        if fields.get("is_anonymous"):
            # FSM records intent, not entitlement. Refunds share the account lock;
            # read the live grant inside this transaction before writing anything.
            access = session.scalar(select(AnonAccessTable.id).where(
                AnonAccessTable.user_id == user_id,
                AnonAccessTable.revoked.is_(False),
            ))
            if access is None:
                raise AnonymousAccessRequired("Anonymous publication requires an active grant")
        if user is None:
            if require_existing:
                return None, []
            user = UsersTable(
                user_id=user_id, profile_version=1, consent_version=1,
                expire_subscription_date=utc_now(), **fields,
                is_approved=True, moderation_status="approved", is_enabled=True,
            )
            session.add(user)
            session.flush()
            Store.payment.sync_profile_entitlement(session.connection(), user_id)
            session.refresh(user)
            record(session.connection(), "profile", user_id)
        else:
            significant = media_paths is not None or not update_media or any(
                key in fields and fields[key] != getattr(user, key)
                for key in ("age", "sex", "city", "city_id", "text")
            )
            banned = user.moderation_status == "rejected"
            for key, value in fields.items():
                setattr(user, key, value)
            user.profile_version = (user.profile_version or 1) + 1
            user.consent_version = (user.consent_version or 1) + int(significant)
            user.is_approved = not banned
            user.moderation_status = "rejected" if banned else "approved"
            if publish:
                user.is_enabled = not banned

        if media_paths is not None:
            old_paths = list(session.scalars(
                select(MediaTable.path).where(MediaTable.user_id == user_id)
            ))
            session.execute(delete(MediaTable).where(MediaTable.user_id == user_id))
            session.add_all([
                MediaTable(user_id=user_id, path=path, profile_version=user.profile_version)
                for path in media_paths
            ])
        elif update_media:
            session.execute(update(MediaTable).where(MediaTable.user_id == user_id).values(
                profile_version=user.profile_version
            ))
        session.add(OutboxTable(entity_id=user_id, entity_type="user", operation="index"))
        session.flush()
    _invalidate(user_id, user.id)
    return user, old_paths


def delete_profile(user_id: int) -> list[str]:
    """Delete every SQL dependency without pagination; preserve persistent blocks.

    Anonymous analytics totals and entitlement revocation follow UsersRepository
    deletion rules. Files and other external effects belong after this commit.
    """
    with Session(Store.engine) as session, session.begin():
        session.execute(text("SELECT pg_advisory_xact_lock(:user_id)"), {"user_id": user_id})
        user = session.scalar(
            select(UsersTable).where(UsersTable.user_id == user_id).with_for_update()
        )
        if user is None:
            return []
        row_id = user.id
        paths = list(session.scalars(
            select(MediaTable.path).where(MediaTable.user_id == user_id)
        ))
        for model, condition in (
            (MediaTable, MediaTable.user_id == user_id),
            (SwipeTable, (SwipeTable.user_id == user_id) | (SwipeTable.target_user_id == user_id)),
            (MatchTable, (MatchTable.first_user_id == user_id) | (MatchTable.second_user_id == user_id)),
            (BlockTable, (BlockTable.user_id == user_id) | (BlockTable.blocked_user_id == user_id)),
            (ViewTable, (ViewTable.user_id == user_id) | (ViewTable.target_user_id == user_id)),
            (ComplaintTable, (ComplaintTable.user_id == user_id) | (ComplaintTable.target_user_id == user_id)),
            (AdminTable, AdminTable.user_id == user_id),
        ):
            session.execute(delete(model).where(condition))

        # LIKE only narrows candidates. Ownership is an exact JSON field check.
        rows = session.scalars(select(FsmStateTable).where(
            FsmStateTable.storage_key.like(f"%{user_id}%")
        ))
        for row in rows:
            try:
                parts = json.loads(row.storage_key)
            except (TypeError, ValueError):
                continue
            if isinstance(parts, list) and len(parts) > 2 and parts[2] == user_id:
                session.delete(row)

        session.execute(update(AnonAccessTable).where(
            AnonAccessTable.user_id == user_id
        ).values(revoked=True))
        forget(session.connection(), user_id)
        record(session.connection(), "deleted")
        session.delete(user)
        session.add(OutboxTable(entity_id=user_id, entity_type="user", operation="delete"))
    _invalidate(user_id, row_id)
    return paths
