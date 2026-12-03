"""Фоновая синхронизация PostgreSQL → Elasticsearch через outbox."""

import asyncio

import config
from store import Store
from store.elastic.indexer import delete_profile, index_profile
from telegram.utilits.metrics import track
from telegram.utilits.log_limiter import warn_limited


def enqueue_sync(user_id: int, operation: str) -> int:
    """Поставить задачу в outbox вместо прямого вызова ES."""
    return Store.outbox.enqueue(user_id, operation)


async def sync_worker() -> None:
    while True:
        processed = False
        try:
            events = await asyncio.to_thread(Store.outbox.claim_batch, 20)
            processed = bool(events)
            for event in events:
                try:
                    if event.operation == "index":
                        user = await asyncio.to_thread(
                            Store.user.get_by_user_id, event.entity_id
                        )
                        if user:
                            await asyncio.to_thread(index_profile, user)
                    elif event.operation == "delete":
                        await asyncio.to_thread(delete_profile, event.entity_id)
                    await asyncio.to_thread(Store.outbox.mark_done, event.id)
                except Exception as exc:
                    await asyncio.to_thread(
                        Store.outbox.mark_failed, event.id, str(exc)
                    )
                    await asyncio.to_thread(track, "outbox_failed")
        except Exception as exc:
            warn_limited(config.logger, "outbox", f"[outbox] Ошибка синхронизации: {exc}")
        # Когда очередь пуста — реже опрашиваем БД; при работе — сразу следующая пачка
        await asyncio.sleep(1 if processed else 15)
