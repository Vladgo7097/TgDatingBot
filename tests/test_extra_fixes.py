import asyncio
import time
from datetime import timedelta
from types import SimpleNamespace

from store import Store
from telegram.utilits.log_limiter import warn_limited
from telegram.utilits.send import _send_single_file
from telegram.user.handlers.complaints import st_complaint_message
from telegram.user.handlers.profile import delete_user_data
from utilits.dt import utc_now

TARGET = 777777771
AUTHORS = [777777770, 777777769, 777777768, 777777767, 777777766, 777777765]


def _user(uid):
    Store.user.create(
        user_id=uid, name=str(uid), age=30, city="X", sex=False, text="t",
        is_approved=True, moderation_status="approved", is_enabled=True,
        profile_version=1, consent_version=1, expire_subscription_date=utc_now(),
    )


def test_log_limiter_suppresses_duplicates():
    class Logger:
        def __init__(self):
            self.messages = []

        def warning(self, text):
            self.messages.append(text)

    logger = Logger()
    warn_limited(logger, "unique_test_key", "одинаковое")
    warn_limited(logger, "unique_test_key", "одинаковое")
    assert logger.messages == ["одинаковое"]


def test_complaint_limit_per_target():
    try:
        for uid in [TARGET] + AUTHORS:
            _user(uid)
        for author in AUTHORS[:5]:
            Store.complaint.create(
                user_id=author, user_message_id=author,
                target_user_id=TARGET, complaint_type=1, status=0,
            )

        answers = []

        async def answer(text=None, **kwargs):
            answers.append(text)

        message = SimpleNamespace(
            from_user=SimpleNamespace(id=AUTHORS[5]),
            message_id=9999,
            answer=answer,
        )

        class State:
            async def get_data(self):
                return {"complaint_target_user_id": TARGET, "complaint_type": 1}

            async def clear(self):
                return None

        # Production counts complaints within a 1-hour window, not "since now":
        # using bare utc_now() races with the INSERT timestamp and fails on UTC DBs.
        since = utc_now() - timedelta(hours=1)
        before = Store.complaint.count_recent_by_target(TARGET, since)
        asyncio.run(st_complaint_message(message, State()))
        after = Store.complaint.count_recent_by_target(TARGET, since)

        assert before == 5
        assert after == 5
        assert any("много жалоб" in text for text in answers)
    finally:
        for uid in [TARGET] + AUTHORS:
            delete_user_data(uid)


def test_online_count_uses_shared_db_state():
    from telegram.utilits.online import online_count

    uid = 700100
    try:
        before = online_count()
        Store.rate_limit.hit(uid, 1)
        assert online_count() >= before + 1
    finally:
        with Store.engine.begin() as conn:
            conn.execute(
                __import__("sqlalchemy").text(
                    'DELETE FROM "RateLimits" WHERE user_id = :uid'
                ),
                {"uid": uid},
            )


def test_alert_claim_is_distributed_safe():
    name = "test_alert_claim"
    now = int(time.time())
    try:
        assert Store.metrics.claim_alert(name, now, 3600) is True
        assert Store.metrics.claim_alert(name, now, 3600) is False
        assert Store.metrics.claim_alert(name, now + 3601, 3600) is True
    finally:
        with Store.engine.begin() as conn:
            conn.execute(
                __import__("sqlalchemy").text('DELETE FROM "Metrics" WHERE name = :name'),
                {"name": name},
            )


def test_send_single_file_supports_voice_video_note_sticker(tmp_path):
    path = tmp_path / "item.ogg"
    path.write_bytes(b"data")

    class Bot:
        def __init__(self):
            self.calls = []

        async def send_voice(self, **kwargs):
            self.calls.append("voice")

        async def send_video_note(self, **kwargs):
            self.calls.append("video_note")

        async def send_sticker(self, **kwargs):
            self.calls.append("sticker")

    bot = Bot()
    for file_type in ("voice", "video_note", "sticker"):
        asyncio.run(_send_single_file(bot, 1, str(path), file_type))
    assert bot.calls == ["voice", "video_note", "sticker"]
