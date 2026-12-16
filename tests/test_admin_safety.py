import asyncio
import time

from store import Store
from telegram.utilits.audit import log_admin_action
from utilits.dt import utc_now

VIEWER, TARGET = 777777776, 777777775
ADMIN1, ADMIN2 = 8350367322, 8350367323


def _user(uid, approved=True):
    Store.user.create(
        user_id=uid, name=str(uid), age=30, city="X", sex=False, text="t",
        is_approved=approved,
        moderation_status="approved" if approved else "pending",
        is_enabled=True, profile_version=1, consent_version=1,
        expire_subscription_date=utc_now(),
    )


def test_admins_get_different_complaints():
    try:
        _user(VIEWER)
        for i in range(2):
            Store.complaint.create(
                user_id=VIEWER, user_message_id=1000 + i,
                complaint_type=0, status=0,
            )
        first = Store.complaint.claim_next(0, ADMIN1)
        second = Store.complaint.claim_next(0, ADMIN2)
        third = Store.complaint.claim_next(0, ADMIN1)

        assert first is not None and second is not None
        assert first.id != second.id
        assert third is None
        assert first.admin_id == ADMIN1
        assert first.claimed_at is not None
    finally:
        from telegram.user.handlers.profile import delete_user_data

        delete_user_data(VIEWER)


def test_complaint_reply_lookup_is_admin_scoped():
    A1, A2 = 991000000001, 991000000002
    U1, U2 = 991000000003, 991000000004
    try:
        for uid in (U1, U2):
            _user(uid)
        c1 = Store.complaint.create(
            user_id=U1, user_message_id=1, complaint_type=0, status=1,
            admin_id=A1, admin_message_id=777,
        )
        c2 = Store.complaint.create(
            user_id=U2, user_message_id=2, complaint_type=0, status=1,
            admin_id=A2, admin_message_id=777,
        )
        assert Store.complaint.get_by_admin_message_id(777, admin_id=A1).id == c1
        assert Store.complaint.get_by_admin_message_id(777, admin_id=A2).id == c2
    finally:
        from telegram.user.handlers.profile import delete_user_data

        delete_user_data(U1)
        delete_user_data(U2)


def test_audit_log_records_action():
    try:
        asyncio.run(log_admin_action(ADMIN1, "test_action", TARGET, "detail=1"))
        rows = Store.admin_action.list(actor_id=ADMIN1, action="test_action")
        assert len(rows) == 1
        assert rows[0].target_id == TARGET
    finally:
        for row in Store.admin_action.list(actor_id=ADMIN1, action="test_action"):
            Store.admin_action.delete(row.id)


def test_alert_timestamp_hidden_from_metrics():
    name = "alert_test_metric"
    try:
        assert Store.metrics.claim_alert(name, int(time.time()), 3600) is True
        assert name not in Store.metrics.get_all()
    finally:
        with Store.engine.begin() as conn:
            conn.execute(
                __import__("sqlalchemy").text(
                    'DELETE FROM "Metrics" WHERE name = :name'
                ),
                {"name": name},
            )


def test_swipe_rejects_unapproved_target():
    from telegram.utilits.matching import register_swipe

    try:
        _user(VIEWER)
        _user(TARGET, approved=False)
        result = register_swipe(VIEWER, TARGET, 1, 1)
        assert result == (False, False, None)
        assert Store.swipe.list(user_id=VIEWER, target_user_id=TARGET) == [], (
            "свайп всё равно записался при раннем выходе"
        )
    finally:
        from telegram.user.handlers.profile import delete_user_data

        delete_user_data(VIEWER)
        delete_user_data(TARGET)


def test_profile_edit_keeps_ban_status():
    from telegram.user.handlers.profile import _update_profile

    try:
        _user(VIEWER)
        Store.user.update(
            Store.user.get_by_user_id(VIEWER).id,
            is_approved=False,
            is_enabled=False,
            moderation_status="rejected",
        )
        _update_profile(VIEWER, name="Новое имя")
        user = Store.user.get_by_user_id(VIEWER)
        assert user.moderation_status == "rejected"
        assert user.is_approved is False
        assert user.is_enabled is False
    finally:
        from telegram.user.handlers.profile import delete_user_data

        delete_user_data(VIEWER)


def test_banned_user_cannot_swipe_or_search():
    from telegram.utilits.matching import register_swipe
    from store.elastic import find_next_profile

    try:
        _user(VIEWER)
        _user(TARGET)
        Store.user.update(
            Store.user.get_by_user_id(VIEWER).id,
            is_approved=False,
            is_enabled=False,
            moderation_status="rejected",
        )
        assert register_swipe(VIEWER, TARGET, 1, 1) == (False, False, None)
        assert find_next_profile(VIEWER) is None
    finally:
        from telegram.user.handlers.profile import delete_user_data

        delete_user_data(VIEWER)
        delete_user_data(TARGET)
