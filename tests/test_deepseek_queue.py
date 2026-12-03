from store import Store
from utilits.dt import utc_now

A, B = 991100000001, 991100000002


def test_complaint_ai_queue():
    try:
        for uid in (A, B):
            Store.user.create(
                user_id=uid, name=str(uid), age=30, city="X", sex=False, text="t",
                is_approved=True, moderation_status="approved", is_enabled=True,
                profile_version=1, consent_version=1, expire_subscription_date=utc_now(),
            )
        cid = Store.complaint.create(
            user_id=A, user_message_id=1, target_user_id=B,
            complaint_type=1, status=0,
        )
        Store.complaint.enqueue_ai(cid)
        assert any(row.id == cid for row in Store.complaint.list_ai_pending())

        assert Store.complaint.mark_ai_processing(cid) is True
        assert Store.complaint.mark_ai_processing(cid) is False

        Store.complaint.save_ai_result(cid, "violation", "тестовое заключение")
        row = Store.complaint.get(cid)
        assert row.ai_status == "done"
        assert row.ai_verdict == "violation"
        assert row.ai_reviewed_at is not None
    finally:
        from telegram.user.handlers.profile import delete_user_data

        delete_user_data(A)
        delete_user_data(B)
