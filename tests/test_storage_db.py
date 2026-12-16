import asyncio
import os

import pytest

pytestmark = pytest.mark.skipif(
    os.getenv("RUN_DB_TESTS") != "1",
    reason="нужен запущенный PostgreSQL; RUN_DB_TESTS=1",
)


def test_fsm_state_survives_new_storage_instance():
    from aiogram.fsm.storage.base import StorageKey
    from sqlalchemy.orm import Session

    from store import Store
    from store.models import FsmStateTable
    from telegram.storage import PostgresStorage

    key = StorageKey(bot_id=999, chat_id=888, user_id=777)

    async def scenario():
        first = PostgresStorage()
        await first.set_state(key, "ProfileStates:waiting_name")
        await first.set_data(key, {"name": "Анна"})

        second = PostgresStorage()
        assert await second.get_state(key) == "ProfileStates:waiting_name"
        assert (await second.get_data(key))["name"] == "Анна"

        await second.set_state(key, None)
        await second.set_data(key, {})
        assert await second.get_state(key) is None

    asyncio.run(scenario())

    with Session(Store.engine) as session:
        storage_key = PostgresStorage._storage_key(key)
        row = session.query(FsmStateTable).filter(
            FsmStateTable.storage_key == storage_key
        ).first()
        if row:
            session.delete(row)
            session.commit()


def test_event_isolation_serializes_independent_storage_instances():
    """Independent caches/connections emulate handlers in separate processes."""
    from aiogram.fsm.storage.base import StorageKey
    from sqlalchemy.orm import Session

    from store import Store
    from store.models import FsmStateTable
    from telegram.storage import PostgresStorage

    key = StorageKey(bot_id=999, chat_id=888, user_id=778)
    first, second = PostgresStorage(), PostgresStorage()
    first_lock, second_lock = first.create_isolation(), second.create_isolation()

    async def scenario():
        await first.set_state(key, "photos")
        await first.set_data(key, {"medias": []})
        # Prime an independent cache before either update; it must be invalidated.
        assert await second.get_data(key) == {"medias": []}
        entered, finish = asyncio.Event(), asyncio.Event()

        async def photo(storage, isolation, file_id):
            async with isolation.lock(key):
                data = await storage.get_data(key)
                if file_id == "first":
                    entered.set()
                    await finish.wait()
                data["medias"].append(file_id)
                await storage.set_data(key, data)

        task = asyncio.create_task(photo(first, first_lock, "first"))
        await entered.wait()
        waiter = asyncio.create_task(photo(second, second_lock, "second"))
        await asyncio.sleep(0.1)
        assert not waiter.done()
        finish.set()
        await asyncio.wait_for(asyncio.gather(task, waiter), 5)
        assert await first.get_data(key) == {"medias": ["first", "second"]}

    try:
        asyncio.run(scenario())
    finally:
        async def close():
            await first_lock.close()
            await second_lock.close()
            await first.close()
            await second.close()

        asyncio.run(close())
        with Session(Store.engine) as session:
            session.query(FsmStateTable).filter(
                FsmStateTable.storage_key == PostgresStorage._storage_key(key)
            ).delete()
            session.commit()
