from concurrent.futures import ThreadPoolExecutor

from store import Store
from telegram.user.handlers import start as start_handlers


def test_first_start_counted_once_under_concurrency(monkeypatch):
    uid = 999000777
    for row in Store.start.list(user_id=uid):
        Store.start.delete(row.id)

    tracked = []
    monkeypatch.setattr(
        start_handlers, "track", lambda name, **kwargs: tracked.append(name)
    )

    try:
        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(start_handlers.mark_first_start, [uid] * 8))

        assert results.count(True) == 1
        assert results.count(False) == 7
        assert tracked == ["bot_starts"]
        assert Store.start.count(user_id=uid) == 1
    finally:
        for row in Store.start.list(user_id=uid):
            Store.start.delete(row.id)
