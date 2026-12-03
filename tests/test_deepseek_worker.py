import asyncio
from types import SimpleNamespace

import config
import telegram.utilits.deepseek_worker as dw
from store import Store
from utilits.dt import utc_now

A, B = 992200000001, 992200000002


def test_parse_verdict_json():
    assert dw.parse_verdict('```json\n{"verdict":"violation","reason":"оскорбления"}\n```') == (
        "violation", "оскорбления"
    )
    assert dw.parse_verdict('{"verdict": "allowed", "reason": "норма"}')[0] == "allowed"
    assert dw.parse_verdict("ничего не понятно")[0] == "unclear"


def test_build_prompt_contains_materials():
    prompt = dw.build_prompt("жалоба текст", "анкета текст")
    assert "жалоба текст" in prompt and "анкета текст" in prompt


def test_process_one_saves_result_and_notifies(monkeypatch):
    async def fake_browser(prompt):
        return '{"verdict":"violation","reason":"тест"}'

    notified = []

    async def fake_notify(bot, text, reply_markup=None):
        notified.append((text, reply_markup))

    monkeypatch.setattr(dw, "review_with_browser", fake_browser)
    monkeypatch.setattr(dw, "notify_admins", fake_notify)
    try:
        for uid in (A, B):
            Store.user.create(
                user_id=uid, name=str(uid), age=30, city="X", sex=False, text=" profile ",
                is_approved=True, moderation_status="approved", is_enabled=True,
                profile_version=1, consent_version=1, expire_subscription_date=utc_now(),
            )
        cid = Store.complaint.create(
            user_id=A, user_message_id=1, target_user_id=B,
            complaint_type=1, status=0,
        )
        Store.complaint.enqueue_ai(cid, "жалоба наields текст")
        asyncio.run(dw._process_one(Store.complaint.get(cid), SimpleNamespace()))

        row = Store.complaint.get(cid)
        assert row.ai_status == "done"
        assert row.ai_verdict == "violation"
        assert notified and "жалоб" in notified[0][0].lower()
    finally:
        from telegram.user.handlers.profile import delete_user_data

        delete_user_data(A)
        delete_user_data(B)
