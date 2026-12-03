import asyncio
from types import SimpleNamespace

from store import Store
from telegram.user.handlers.start import (
    _docs_content,
    cb_start_continue,
    cmd_start,
)

UID = 980000000001


class FakeMessage:
    def __init__(self):
        self.answers = []

    async def answer(self, text=None, **kwargs):
        self.answers.append(text)
        return self


class FakeBot:
    async def send_message(self, **kwargs):
        return None


async def noop(*args, **kwargs):
    return None


def test_docs_content_uses_plain_text_with_entities():
    text, entities = _docs_content()
    assert "<b>" not in text and "<a " not in text
    types = {entity.type for entity in entities}
    assert {"custom_emoji", "bold", "text_link"} <= types
    first_link = next(e for e in entities if e.type == "text_link")
    assert first_link.url
    assert first_link.offset > 0 and first_link.length > 0


def test_start_skips_rules_when_consent_exists():
    Store.consent.accept(UID, "offer")
    message = FakeMessage()

    class State:
        async def clear(self):
            return None

    try:
        asyncio.run(
            cmd_start(
                SimpleNamespace(
                    from_user=SimpleNamespace(id=UID),
                    chat=SimpleNamespace(id=UID),
                    bot=FakeBot(),
                    answer=message.answer,
                ),
                State(),
            )
        )
        assert message.answers == ["Выберите действие:"]
    finally:
        with Store.engine.begin() as conn:
            conn.execute(
                __import__("sqlalchemy").text(
                    'DELETE FROM "Consents" WHERE user_id = :uid'
                ),
                {"uid": UID},
            )


def test_continue_shows_rules_for_new_user():
    message = FakeMessage()
    callback = SimpleNamespace(
        from_user=SimpleNamespace(id=990000000001),
        message=message,
        bot=FakeBot(),
        answer=noop,
    )
    asyncio.run(cb_start_continue(callback))
    assert message.answers
    assert "Прежде чем начать" in message.answers[0]


def test_continue_skips_rules_when_consent_exists():
    Store.consent.accept(UID, "offer")
    message = FakeMessage()
    callback = SimpleNamespace(
        from_user=SimpleNamespace(id=UID),
        message=message,
        bot=FakeBot(),
        answer=noop,
    )
    try:
        asyncio.run(cb_start_continue(callback))
        assert message.answers == ["Выберите действие:"]
    finally:
        with Store.engine.begin() as conn:
            conn.execute(
                __import__("sqlalchemy").text(
                    'DELETE FROM "Consents" WHERE user_id = :uid'
                ),
                {"uid": UID},
            )
