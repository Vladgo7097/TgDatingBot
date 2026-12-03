"""Удаление анкеты не должно стирать FSM других пользователей."""

import json
from types import SimpleNamespace

from sqlalchemy.orm import Session

from store import Store
from store.models import FsmStateTable
from telegram.storage import PostgresStorage
from telegram.user.handlers.profile import delete_user_data
from utilits.dt import utc_now

A = 88000000001
B = 880000000012  # содержит ID A как подстроку


def _make_user(uid: int) -> None:
    Store.user.create(
        user_id=uid, name=str(uid), age=30, city="X", sex=False, text="t",
        is_approved=True, moderation_status="approved", is_enabled=True,
        profile_version=1, consent_version=1, expire_subscription_date=utc_now(),
    )


def _storage_key(uid: int) -> str:
    return PostgresStorage._storage_key(
        SimpleNamespace(
            bot_id=1,
            chat_id=uid,
            user_id=uid,
            thread_id=None,
            business_connection_id=None,
            destiny="default",
            is_guest=False,
        )
    )


def test_delete_profile_does_not_wipe_other_users_fsm():
    keys = {}
    try:
        _make_user(A)
        _make_user(B)
        keys = {uid: _storage_key(uid) for uid in (A, B)}
        with Session(Store.engine) as s:
            for uid, storage_key in keys.items():
                s.add(FsmStateTable(storage_key=storage_key, state="ProfileStates:waiting_age", data_json="{}"))
            s.commit()

        delete_user_data(A)

        with Session(Store.engine) as s:
            rows = {row.storage_key for row in s.query(FsmStateTable).all()}
        assert keys[A] not in rows
        assert keys[B] in rows, "FSM другого пользователя был удалён по подстроке ID"
    finally:
        for uid in (A, B):
            delete_user_data(uid)
        with Session(Store.engine) as s:
            for storage_key in keys.values():
                row = s.query(FsmStateTable).filter(
                    FsmStateTable.storage_key == storage_key
                ).first()
                if row:
                    s.delete(row)
            s.commit()
