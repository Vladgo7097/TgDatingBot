import asyncio
from types import SimpleNamespace

import telegram.middlewares.rate_limit as rate_limit
from store import Store
from telegram.middlewares.rate_limit import RateLimitMiddleware

U1, U2, U3 = 700001, 700002, 700007


class Counter:
    def __init__(self):
        self.calls = 0

    async def handler(self, event, data):
        self.calls += 1
        return "ok"


def event(user_id: int, *, callback: bool = False):
    payload = SimpleNamespace(id=user_id)
    if callback:
        return SimpleNamespace(from_user=payload, data="btn", answer=None)
    return SimpleNamespace(from_user=payload, text="hello")


def cleanup():
    with Store.engine.begin() as conn:
        conn.execute(
            __import__("sqlalchemy").text(
                'DELETE FROM "RateLimits" WHERE user_id IN (:a, :b, :c)'
            ),
            {"a": U1, "b": U2, "c": U3},
        )


def test_limit_and_window(monkeypatch):
    fake_now = [1000.0]
    monkeypatch.setattr(rate_limit.time, "time", lambda: fake_now[0])
    try:
        async def scenario():
            counter = Counter()
            middleware = RateLimitMiddleware(limit=2, window=10.0)

            await middleware(counter.handler, event(U1), {})
            await middleware(counter.handler, event(U1), {})
            await middleware(counter.handler, event(U1), {})  # лимит
            assert counter.calls == 2

            # Другой пользователь не зависит от первого
            await middleware(counter.handler, event(U2), {})
            assert counter.calls == 3

            fake_now[0] = 1011.0  # следующее окно
            await middleware(counter.handler, event(U1), {})
            assert counter.calls == 4

        asyncio.run(scenario())
    finally:
        cleanup()


def test_callbacks_are_limited_too():
    try:
        async def scenario():
            counter = Counter()
            middleware = RateLimitMiddleware(limit=3, window=10.0)

            for _ in range(5):
                await middleware(counter.handler, event(U3, callback=True), {})
            assert counter.calls == 3

        asyncio.run(scenario())
    finally:
        cleanup()
