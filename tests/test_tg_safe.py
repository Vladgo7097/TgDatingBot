import asyncio

from aiogram.exceptions import TelegramRetryAfter
from aiogram.methods import SendMessage

import telegram.utilits.tg_safe as tg_safe


def test_safe_send_retries_after(monkeypatch):
    sleeps = []

    async def fake_sleep(delay):
        sleeps.append(delay)

    monkeypatch.setattr(tg_safe.asyncio, "sleep", fake_sleep)

    calls = {"n": 0}

    async def method():
        calls["n"] += 1
        if calls["n"] == 1:
            raise TelegramRetryAfter(
                SendMessage(chat_id=1, text="x"), "Too Many Requests", 1
            )
        return "ok"

    result = asyncio.run(tg_safe.safe_send(method))
    assert result == "ok"
    assert calls["n"] == 2
    assert sleeps == [1.1]
