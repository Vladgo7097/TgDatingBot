import asyncio

from aiogram.fsm.storage.base import StorageKey
from sqlalchemy.orm import Session

from store import Store
from store.models import FsmStateTable
from telegram.storage import PostgresStorage
from telegram.user.handlers.profile import delete_user_data
from utilits.dt import utc_now

A, B = 777777780, 777777779


def _make(uid):
    Store.user.create(
        user_id=uid, name=str(uid), age=30, city="X", sex=False, text="t",
        is_approved=True, moderation_status="approved", is_enabled=True,
        profile_version=1, consent_version=1, expire_subscription_date=utc_now(),
    )


def test_contact_send_claimed_once():
    try:
        _make(A)
        _make(B)
        match_id = Store.match.create(
            first_user_id=min(A, B), second_user_id=max(A, B),
            first_version=1, second_version=1,
        )
        Store.match.update(match_id, first_revealed=True, second_revealed=True)
        assert Store.match.claim_contact_send(match_id) is True
        assert Store.match.claim_contact_send(match_id) is False
    finally:
        delete_user_data(A)
        delete_user_data(B)


def test_delete_user_removes_fsm():
    uid = 777777778
    key = StorageKey(bot_id=1, chat_id=uid, user_id=uid)
    try:
        _make(uid)
        asyncio.run(PostgresStorage().set_data(key, {"step": 1}))
        with Session(Store.engine) as session:
            before = session.query(FsmStateTable).filter(
                FsmStateTable.storage_key.like(f"%{uid}%")
            ).count()
        assert before == 1

        delete_user_data(uid)
        with Session(Store.engine) as session:
            after = session.query(FsmStateTable).filter(
                FsmStateTable.storage_key.like(f"%{uid}%")
            ).count()
        assert after == 0
    finally:
        delete_user_data(uid)
