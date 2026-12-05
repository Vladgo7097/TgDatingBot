from concurrent.futures import ThreadPoolExecutor

from store import Store
from telegram.user.handlers.start import mark_first_start


def test_first_start_counted_once_under_concurrency():
    uid = 999000777
    for row in Store.start.list(user_id=uid):
        Store.start.delete(row.id)

    before = Store.metrics.get_all().get("bot_starts", 0)
    try:
        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(mark_first_start, [uid] * 8))

        assert results.count(True) == 1
        assert results.count(False) == 7
        assert Store.start.count(user_id=uid) == 1
        after = Store.metrics.get_all().get("bot_starts", 0)
        assert after == before + 1
    finally:
        for row in Store.start.list(user_id=uid):
            Store.start.delete(row.id)
