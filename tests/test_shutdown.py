import asyncio
from types import SimpleNamespace

import main
import pytest

pytestmark = pytest.mark.no_database


def test_shutdown_cleans_tasks_metrics_and_resources(monkeypatch):
    calls = {"flushed": False, "disposed": False}

    def flush():
        calls["flushed"] = True

    fake_store = SimpleNamespace(
        metrics=SimpleNamespace(flush=flush),
        engine=SimpleNamespace(dispose=lambda: calls.update(disposed=True)),
    )
    monkeypatch.setattr(main, "Store", fake_store)

    session = SimpleNamespace(closed=False)

    async def close():
        session.closed = True

    bot = SimpleNamespace(bot=SimpleNamespace(session=SimpleNamespace(close=close)))

    async def scenario():
        task = asyncio.create_task(asyncio.sleep(100))
        await main.shutdown(bot, [task])
        return task

    task = asyncio.run(scenario())
    assert task.cancelled()
    assert calls["flushed"] is True
    assert calls["disposed"] is True
    assert session.closed is True
