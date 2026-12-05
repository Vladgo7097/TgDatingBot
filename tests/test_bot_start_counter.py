from store import Store
from telegram.user.handlers.start import mark_first_start


def test_first_start_counted_once():
    uid = 999000777
    for row in Store.start.list(user_id=uid):
        Store.start.delete(row.id)

    before = Store.metrics.get_all().get("bot_starts", 0)
    assert mark_first_start(uid) is True
    assert mark_first_start(uid) is False

    after = Store.metrics.get_all().get("bot_starts", 0)
    assert after == before + 1
    assert Store.start.count(user_id=uid) == 1

    for row in Store.start.list(user_id=uid):
        Store.start.delete(row.id)
