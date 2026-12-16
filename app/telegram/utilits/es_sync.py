"""Фоновая синхронизация PostgreSQL → Elasticsearch через outbox."""

import asyncio
import hashlib

from sqlalchemy import text
from sqlalchemy.orm import Session

import config
from store import Store
from store.models import UsersTable
from store.elastic.indexer import delete_profile, index_profile
from telegram.utilits.metrics import track
from telegram.utilits.log_limiter import warn_limited
from telegram.utilits.audit import run_sync


def enqueue_sync(user_id: int, operation: str) -> int:
    """Поставить задачу в outbox вместо прямого вызова ES."""
    return Store.outbox.enqueue(user_id, operation)


def _apply_current_profile(entity_id: int) -> None:
    """Reconcile from SQL, ignoring obsolete operation names and user caches.

    Serialize ES writes per entity even when an expired lease is reclaimed by a
    second worker. A delayed delete then indexes a recreated, active profile.
    """
    value = int.from_bytes(hashlib.sha256(f"es:{entity_id}".encode()).digest()[:8], "big", signed=True)
    with Session(Store.engine) as session, session.begin():
        session.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": value})
        user = session.query(UsersTable).filter(UsersTable.user_id == entity_id).first()
        if user and user.is_enabled and user.is_approved:
            index_profile(user)
        else:
            delete_profile(entity_id)


async def _process_batch(events) -> None:
    for event in events:
        try:
            await run_sync(_apply_current_profile, event.entity_id)
            await run_sync(Store.outbox.mark_done, event.id, lease_token=getattr(event, "lease_token", None))
        except Exception as exc:
            try:
                await run_sync(Store.outbox.mark_failed, event.id, str(exc), lease_token=getattr(event, "lease_token", None))
            except Exception as failure:
                # The lease will recover this row; still process the rest of
                # the claimed batch when recording one failure also fails.
                warn_limited(config.logger, "outbox:failure", f"[outbox] Не удалось записать повтор: {failure}")
            track("outbox_failed")


async def sync_worker() -> None:
    while True:
        processed = False
        try:
            await run_sync(Store.outbox.reset_stale)
            events = await run_sync(Store.outbox.claim_batch, 20)
            processed = bool(events)
            await _process_batch(events)
        except Exception as exc:
            warn_limited(config.logger, "outbox", f"[outbox] Ошибка синхронизации: {exc}")
        # Когда очередь пуста — реже опрашиваем БД; при работе — сразу следующая пачка
        await asyncio.sleep(1 if processed else 15)
