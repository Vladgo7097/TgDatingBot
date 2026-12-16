import asyncio
import logging
from types import SimpleNamespace

from aiogram.types import Chat, Message, User

from telegram.middlewares.logging import UserActionLoggingMiddleware
from store import Store
import pytest

pytestmark = pytest.mark.no_database


@pytest.fixture(autouse=True)
def fake_activity(monkeypatch):
    monkeypatch.setattr(Store.start, "record_activity", lambda *args: None)


def test_logging_does_not_leak_message_text(caplog):
    message = Message(
        message_id=1,
        date=0,
        chat=Chat(id=1, type="private"),
        from_user=User(id=42, is_bot=False, first_name="Анна"),
        text="СЕКРЕТНОЕ_СООБЩЕНИЕ",
    )

    async def handler(event, data):
        return "ok"

    with caplog.at_level(logging.INFO):
        asyncio.run(UserActionLoggingMiddleware()(handler, message, {}))

    assert "СЕКРЕТНОЕ_СООБЩЕНИЕ" not in caplog.text
    assert "user_id=42" in caplog.text
    assert "event=message" in caplog.text
    assert "status=ok" in caplog.text


def test_logging_does_not_leak_caption(caplog):
    message = Message(
        message_id=2,
        date=0,
        chat=Chat(id=1, type="private"),
        from_user=User(id=43, is_bot=False, first_name="Мария"),
        caption="ФОТО_С_ИМЕНЕМ",
    )

    async def handler(event, data):
        return "ok"

    with caplog.at_level(logging.INFO):
        asyncio.run(UserActionLoggingMiddleware()(handler, message, {}))

    assert "ФОТО_С_ИМЕНЕМ" not in caplog.text
    assert "event=message" in caplog.text
