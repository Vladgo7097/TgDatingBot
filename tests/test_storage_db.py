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
