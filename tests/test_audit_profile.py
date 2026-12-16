"""Regressions for audit A15/A17/A18/A19/A20/A37; Telegram is always stubbed."""

import asyncio
import json
from types import SimpleNamespace

import pytest
from sqlalchemy import event, insert, select
from sqlalchemy.exc import IntegrityError

from store import Store
from store.models import (
    AnalyticsEvent, BillingAccountTable, BlockTable, FsmStateTable, PaymentTable,
    PersistentBlockTable, UsersTable, ViewTable,
)
import telegram.user.handlers.profile as profile
from telegram.user.states.profile import ProfileStates
from telegram.utilits.profile_persistence import AnonymousAccessRequired, save_profile
from telegram.utilits.rich_profile import _profile_sections
from utilits.dt import utc_now

UID = 992000000001
PEER = 992000000002


class State:
    def __init__(self, state=ProfileStates.waiting_photo.state, **data):
        self.state = state
        self.data = dict(data)

    async def get_state(self):
        return self.state

    async def get_data(self):
        return dict(self.data)

    async def update_data(self, **data):
        self.data.update(data)

    async def set_state(self, state):
        self.state = state.state if state else None

    async def clear(self):
        self.state = None
        self.data.clear()


async def noop(*args, **kwargs):
    return None


def test_multiline_answers_survive_rendering_and_editing_other_fields():
    about = "Первая строка\n\nВторой абзац: подробности\nТретья строка"
    activity = "Музыка\n\nИ прогулки"
    text = profile._build_profile_text(about, activity, "Надёжный", "Есть дети")
    answers = profile._parse_profile_text(text)
    assert answers == dict(about=about, activity=activity, partner="Надёжный", family="Есть дети")
    answers["family"] = "Брака не было"
    changed = profile._build_profile_text(**answers)
    sections = dict(_profile_sections(changed))
    assert sections["Сфера деятельности"] == about
    assert sections["Увлечения и хобби"] == activity
    legacy = text.replace("Какого партнера хочется", "Какого партнера хочеться")
    assert profile._parse_profile_text(legacy)["partner"] == "Надёжный"


@pytest.mark.parametrize("state_name,callback", [
    ("waiting_sex", "family:married:current"),
    ("waiting_sex", "sex:unknown:current"),
    ("waiting_find_sex", "sex:male:current"),
    ("waiting_family", "publish:anonymous:current"),
    ("waiting_publish", "family:married:current"),
    ("waiting_publish", "publish:unknown:current"),
    ("waiting_anon_terms", "anon_accept:old"),
    ("waiting_photo", "media:done:old"),
    ("waiting_sex", "sex:male"),
])
def test_stale_step_callbacks_leave_fsm_and_profile_untouched(monkeypatch, state_name, callback):
    monkeypatch.setattr(profile, "CallbackQuery", SimpleNamespace)
    current = getattr(ProfileStates, state_name).state
    state = State(current, step_token="current", step_state=current, medias=["photo"])
    original = dict(state.data)
    answers = []

    async def answer(*args, **kwargs):
        answers.append(kwargs)

    def unexpected_save(*args, **kwargs):
        pytest.fail("A stale callback cannot change the profile")

    monkeypatch.setattr(profile, "save_profile", unexpected_save)
    callback = SimpleNamespace(data=f"user:createprofile:{callback}", answer=answer)
    asyncio.run(profile.st_profile_states(callback, state))
    assert state.state == current
    assert state.data == original
    assert answers == [{"show_alert": True}]


def test_keyboard_token_is_new_for_each_prompt_and_bound_to_state():
    async def scenario():
        state = State(ProfileStates.waiting_sex.state)
        first = await profile._step_keyboard(state, profile.sex_keyboard("sex"))
        second = await profile._step_keyboard(state, profile.sex_keyboard("sex"))
        old = first.inline_keyboard[0][0].callback_data
        new = second.inline_keyboard[0][0].callback_data
        assert len(new.encode()) <= 64
        assert profile._step_callback(old, state.state, state.data) is None
        assert profile._step_callback(new, state.state, state.data) == "user:createprofile:sex:male"
        state.state = ProfileStates.waiting_find_sex.state
        assert profile._step_callback(new, state.state, state.data) is None

    asyncio.run(scenario())


@pytest.mark.parametrize("editing", [False, True])
@pytest.mark.parametrize("cancel_on", [1, 2])
def test_cancel_during_download_cleans_files_and_preserves_new_flow(monkeypatch, tmp_path, editing, cancel_on):
    monkeypatch.setattr(profile, "DOWNLOADS_PATH", str(tmp_path))
    state = State(
        name="Test", age="30", city="X", sex=True,
        about="About", activity="Hobby", partner="Partner", family="Family",
        medias=["first", "second"], step_token="current",
        step_state=ProfileStates.waiting_photo.state,
    )
    if editing:
        state.data.update(edit_mode=True, edit_field="photo")
        monkeypatch.setattr(profile, "CallbackQuery", SimpleNamespace)

    class Bot:
        count = 0

        async def get_file(self, file_id):
            return SimpleNamespace(file_path=f"{file_id}.jpg")

        async def download(self, file, destination):
            with open(destination, "wb") as output:
                output.write(b"photo")
            self.count += 1
            if self.count == cancel_on:
                await state.clear()
                await state.set_state(ProfileStates.waiting_name)
                await state.update_data(new_flow="untouched")

    def unexpected_save(*args, **kwargs):
        pytest.fail("Cancelled uploads cannot publish or replace media")

    monkeypatch.setattr(profile, "save_profile", unexpected_save)
    bot = Bot()
    message = SimpleNamespace(bot=bot, answer=noop, edit_reply_markup=noop)
    if editing:
        update = SimpleNamespace(
            bot=bot, message=message, answer=noop, from_user=SimpleNamespace(id=UID),
            data="user:createprofile:media:done:current",
        )
        asyncio.run(profile.st_profile_states(update, state))
    else:
        asyncio.run(profile._finalize_profile(message, state, UID))
    assert state.state == ProfileStates.waiting_name.state
    assert state.data == {"new_flow": "untouched"}
    assert list(tmp_path.iterdir()) == []


def _create_user(uid, **fields):
    return Store.user.create(
        user_id=uid, name="Before", age=30, city="X", sex=True, text="before",
        profile_version=1, consent_version=1, expire_subscription_date=utc_now(),
        **fields,
    )


def test_media_sql_failure_rolls_back_profile_version_media_and_outbox(tmp_path):
    path = tmp_path / "old.jpg"
    path.write_bytes(b"old")
    try:
        _create_user(UID)
        Store.media.create(user_id=UID, path=str(path), profile_version=1)
        before = Store.outbox.count(entity_id=UID)
        with pytest.raises(IntegrityError):
            save_profile(UID, {"name": "After"}, media_paths=["duplicate.jpg", "duplicate.jpg"])
        user = Store.user.get_by_user_id(UID)
        assert user.name == "Before"
        assert user.profile_version == user.consent_version == 1
        assert [media.path for media in Store.media.list(user_id=UID)] == [str(path)]
        assert Store.outbox.count(entity_id=UID) == before
        assert path.read_bytes() == b"old"
    finally:
        profile.delete_user_data(UID)


def test_media_replacement_keeps_ban_and_updates_all_versions(tmp_path):
    old = tmp_path / "old.jpg"
    old.write_bytes(b"old")
    try:
        _create_user(UID, moderation_status="rejected", is_approved=False, is_enabled=False)
        Store.media.create(user_id=UID, path=str(old), profile_version=1)
        updated, obsolete = save_profile(UID, {"name": "After"}, media_paths=["new.jpg"], publish=True)
        assert updated.moderation_status == "rejected"
        assert not updated.is_approved and not updated.is_enabled
        assert updated.profile_version == updated.consent_version == 2
        media = Store.media.list(user_id=UID)
        assert [(item.path, item.profile_version) for item in media] == [("new.jpg", 2)]
        assert obsolete == [str(old)]
        assert old.exists(), "Persistence must not delete files before its caller sees commit"
    finally:
        profile.delete_user_data(UID)
        old.unlink(missing_ok=True)


def test_new_profile_and_media_are_rolled_back_together():
    fields = dict(name="New", age=30, city="X", sex=True, text="new")
    before = Store.outbox.count(entity_id=UID)
    with pytest.raises(IntegrityError):
        save_profile(UID, fields, media_paths=["duplicate.jpg", "duplicate.jpg"], publish=True)
    assert Store.user.get_by_user_id(UID) is None
    assert Store.media.count(user_id=UID) == 0
    assert Store.outbox.count(entity_id=UID) == before


def test_delete_preserves_financial_journal_but_revokes_anonymous_access():
    charge = "audit-profile-delete-financial"
    try:
        _create_user(UID)
        assert Store.payment.register_stars(
            user_id=UID, charge_id=charge, payment_type="anon", payload=f"anon:{UID}",
            amount=100, currency="XTR", plan_id=None,
        )
        profile.delete_user_data(UID)
        assert Store.user.get_by_user_id(UID) is None
        assert Store.payment.get_by_charge_id(charge).is_applied
        assert not Store.anon_access.has(UID)
    finally:
        profile.delete_user_data(UID)
        with Store.engine.begin() as conn:
            conn.execute(PaymentTable.__table__.delete().where(PaymentTable.charge_id == charge))
            conn.execute(BillingAccountTable.__table__.delete().where(BillingAccountTable.user_id == UID))


def test_delete_sql_failure_rolls_back_dependencies_and_keeps_files(tmp_path):
    old = tmp_path / "old.jpg"
    old.write_bytes(b"old")

    def fail_delete(conn, cursor, statement, parameters, context, executemany):
        if statement.lstrip().startswith('DELETE FROM "Users"'):
            raise RuntimeError("SQL delete failed")

    try:
        _create_user(UID)
        Store.media.create(user_id=UID, path=str(old), profile_version=1)
        Store.anon_access.grant(UID, "audit-delete-rollback")
        before = Store.outbox.count(entity_id=UID)
        event.listen(Store.engine, "before_cursor_execute", fail_delete)
        try:
            with pytest.raises(RuntimeError, match="SQL delete failed"):
                profile.delete_user_data(UID)
        finally:
            event.remove(Store.engine, "before_cursor_execute", fail_delete)
        assert Store.user.get_by_user_id(UID) is not None
        assert Store.media.count(user_id=UID) == 1
        assert Store.anon_access.has(UID)
        assert Store.outbox.count(entity_id=UID) == before
        assert old.read_bytes() == b"old"
    finally:
        profile.delete_user_data(UID)


def test_delete_covers_more_than_ten_thousand_rows_and_keeps_anonymous_totals():
    own_key = json.dumps([1, UID, UID, None, None, "default"])
    peer_key = json.dumps([1, int(f"{UID}2"), int(f"{UID}2"), None, None, "default"])
    try:
        _create_user(UID)
        _create_user(PEER)
        with Store.engine.begin() as conn:
            conn.execute(insert(ViewTable), [
                dict(user_id=UID,
                     target_user_id=PEER,
                     impression_id=f"audit-delete-{index}") for index in range(10005)
            ])
            conn.execute(insert(BlockTable).values(user_id=PEER, blocked_user_id=UID))
            conn.execute(insert(PersistentBlockTable).values(user_id=PEER, blocked_user_id=UID))
            conn.execute(insert(FsmStateTable), [
                dict(storage_key=key, state="ProfileStates:waiting_age", data_json="{}")
                for key in (own_key, peer_key)
            ])
            conn.execute(insert(AnalyticsEvent).values(
                kind="audit_profile", user_id=UID, peer_id=PEER, amount=3,
                event_key=f"audit-profile:{UID}",
            ))
        profile.delete_user_data(UID)
        with Store.engine.connect() as conn:
            assert conn.scalar(select(UsersTable.id).where(UsersTable.user_id == UID)) is None
            assert conn.scalar(select(ViewTable.id).where(
                (ViewTable.user_id == UID) | (ViewTable.target_user_id == UID)
            )) is None
            assert conn.scalar(select(BlockTable.id).where(BlockTable.blocked_user_id == UID)) is None
            assert conn.scalar(select(PersistentBlockTable.id).where(
                PersistentBlockTable.blocked_user_id == UID
            )) is not None
            assert conn.scalar(select(FsmStateTable.id).where(FsmStateTable.storage_key == own_key)) is None
            assert conn.scalar(select(FsmStateTable.id).where(FsmStateTable.storage_key == peer_key)) is not None
            analytics = conn.execute(select(AnalyticsEvent.user_id, AnalyticsEvent.amount).where(
                AnalyticsEvent.event_key == f"audit-profile:{UID}"
            )).one()
            assert tuple(analytics) == (None, 3)
    finally:
        profile.delete_user_data(UID)
        profile.delete_user_data(PEER)
        with Store.engine.begin() as conn:
            conn.execute(PersistentBlockTable.__table__.delete().where(
                PersistentBlockTable.blocked_user_id == UID
            ))
            conn.execute(FsmStateTable.__table__.delete().where(
                FsmStateTable.storage_key.in_([own_key, peer_key])
            ))
            conn.execute(AnalyticsEvent.__table__.delete().where(
                AnalyticsEvent.event_key == f"audit-profile:{UID}"
            ))


def test_delete_cancels_all_auto_subscriptions_before_sql(monkeypatch):
    calls = []

    async def cancel(user_id, charge_id, is_canceled):
        assert user_id == UID and is_canceled
        calls.append(charge_id)
        return True

    monkeypatch.setattr(Store.payment, "active_subscription_charge_ids",
                        lambda uid: ["first-auto", "second-auto"], raising=False)
    monkeypatch.setattr(Store.payment, "mark_subscription_cancelled", lambda *args: None,
                        raising=False)
    monkeypatch.setattr(Store.user, "get_by_user_id", lambda uid: None)
    monkeypatch.setattr(profile, "delete_user_data", lambda uid: calls.append("sql"))
    callback = SimpleNamespace(
        answer=noop, from_user=SimpleNamespace(id=UID),
        message=SimpleNamespace(delete=noop, answer=noop),
        bot=SimpleNamespace(edit_user_star_subscription=cancel, send_message=noop),
    )
    asyncio.run(profile.cb_profile_delete_confirm(callback, State()))
    assert calls == ["first-auto", "second-auto", "sql"]


def test_failed_auto_subscription_cancellation_preserves_profile(monkeypatch):
    answers = []

    async def cancel(*args):
        raise OSError("Telegram unavailable")

    async def answer(text):
        answers.append(text)

    def unexpected_delete(*args):
        pytest.fail("Keep the profile when an active subscription cannot be cancelled")

    monkeypatch.setattr(Store.payment, "active_subscription_charge_ids",
                        lambda uid: ["active-auto"], raising=False)
    monkeypatch.setattr(Store.user, "get_by_user_id", lambda uid: None)
    monkeypatch.setattr(profile, "delete_user_data", unexpected_delete)
    callback = SimpleNamespace(
        answer=noop, from_user=SimpleNamespace(id=UID),
        message=SimpleNamespace(answer=answer),
        bot=SimpleNamespace(edit_user_star_subscription=cancel),
    )
    state = State(sentinel="preserved")
    asyncio.run(profile.cb_profile_delete_confirm(callback, state))
    assert state.data == {"sentinel": "preserved"}
    assert any("Анкета сохранена" in text for text in answers)


@pytest.mark.parametrize("editing", [False, True])
def test_sql_error_cleans_prepared_files_in_both_save_paths(monkeypatch, tmp_path, editing):
    monkeypatch.setattr(profile, "DOWNLOADS_PATH", str(tmp_path))
    state = State(
        name="Test", age="30", city="X", sex=True, medias=["photo"],
        step_token="current", step_state=ProfileStates.waiting_photo.state,
    )

    class Bot:
        async def get_file(self, file_id):
            return SimpleNamespace(file_path="photo.jpg")

        async def download(self, file, destination):
            with open(destination, "wb") as output:
                output.write(b"prepared")

    def fail_commit(*args, **kwargs):
        raise RuntimeError("SQL rollback")

    monkeypatch.setattr(profile, "save_profile", fail_commit)
    bot = Bot()
    message = SimpleNamespace(bot=bot, answer=noop, edit_reply_markup=noop)
    with pytest.raises(RuntimeError, match="SQL rollback"):
        if editing:
            monkeypatch.setattr(profile, "CallbackQuery", SimpleNamespace)
            state.data.update(edit_mode=True, edit_field="photo")
            callback = SimpleNamespace(
                bot=bot, message=message, answer=noop, from_user=SimpleNamespace(id=UID),
                data="user:createprofile:media:done:current",
            )
            asyncio.run(profile.st_profile_states(callback, state))
        else:
            asyncio.run(profile._finalize_profile(message, state, UID))
    assert list(tmp_path.iterdir()) == []
    assert state.state == ProfileStates.waiting_photo.state


def test_cancel_before_finalization_does_not_restart_or_pollute_new_flow(monkeypatch):
    state = State(ProfileStates.waiting_name.state, new_flow="untouched")
    message = SimpleNamespace(bot=SimpleNamespace(), answer=noop)
    asyncio.run(profile._finalize_profile(message, state, UID, expected_step="previous"))
    assert state.state == ProfileStates.waiting_name.state
    assert state.data == {"new_flow": "untouched"}


def _assert_refund_before_finalize(monkeypatch, tmp_path, *, existing):
    uid = 992000000011 if existing else 992000000010
    charge = f"audit-refund-before-finalize:{uid}"
    uploads = tmp_path / "uploads"
    uploads.mkdir()
    monkeypatch.setattr(profile, "DOWNLOADS_PATH", str(uploads))
    old_file = tmp_path / "old.jpg"
    answers = []
    data = dict(
        name="After", age="31", city="Y", sex=True, find_sex="any",
        about="First paragraph\n\nSecond paragraph", activity="Music", partner="Kind",
        family="Есть дети", medias=["new-photo"], is_anonymous=True,
        anonymous_verification=True, step_token="paid-step",
        step_state=ProfileStates.waiting_photo.state,
    )
    state = State(**data)

    class Bot:
        async def get_file(self, file_id):
            return SimpleNamespace(file_path="new.jpg")

        async def download(self, file, destination):
            with open(destination, "wb") as output:
                output.write(b"new photo")

    async def answer(text, **kwargs):
        answers.append((text, kwargs))

    def unexpected_delivery(*args, **kwargs):
        pytest.fail("A refunded anonymous profile must not be published")

    monkeypatch.setattr(profile, "send_profile", unexpected_delivery)
    try:
        if existing:
            _create_user(uid, is_anonymous=True)
            old_file.write_bytes(b"old photo")
            Store.media.create(user_id=uid, path=str(old_file), profile_version=1)
        assert Store.payment.register_stars(
            user_id=uid, charge_id=charge, payment_type="anon", payload=f"anon:{uid}",
            amount=100, currency="XTR", plan_id=None,
        )
        assert Store.anon_access.has(uid)
        payment = Store.payment.get_by_charge_id(charge)
        Store.payment.mark_refunded(payment.id)
        assert not Store.anon_access.has(uid)
        before_outbox = Store.outbox.count(entity_id=uid)

        # A stale cache must never authorize the SQL mutation.
        monkeypatch.setattr(Store.anon_access, "has", lambda user_id: True)
        with pytest.raises(AnonymousAccessRequired):
            save_profile(uid, {"is_anonymous": True}, require_existing=existing)
        asyncio.run(profile._finalize_profile(
            SimpleNamespace(bot=Bot(), answer=answer), state, uid,
            expected_step="paid-step",
        ))

        user = Store.user.get_by_user_id(uid)
        if existing:
            assert user.is_anonymous is False
            assert user.name == "Before" and user.age == 30 and user.text == "before"
            assert user.profile_version == user.consent_version == 1
            assert [item.path for item in Store.media.list(user_id=uid)] == [str(old_file)]
            assert old_file.read_bytes() == b"old photo"
        else:
            assert user is None
            assert Store.media.count(user_id=uid) == 0
        assert Store.outbox.count(entity_id=uid) == before_outbox
        assert list(uploads.iterdir()) == []
        assert state.state == ProfileStates.waiting_anon_terms.state
        for key, value in data.items():
            if key not in {"anonymous_verification", "step_token", "step_state"}:
                assert state.data[key] == value
        assert state.data["anonymous_verification"] is False
        assert state.data["media_operation"] is None
        assert state.data["step_token"] != "paid-step"
        assert state.data["step_state"] == ProfileStates.waiting_anon_terms.state
        assert any("Ответы сохранены" in text for text, _ in answers)
        keyboard = answers[-1][1]["reply_markup"]
        assert profile._step_callback(
            keyboard.inline_keyboard[0][0].callback_data, state.state, state.data,
        ) == "user:createprofile:anon_accept"
        assert Store.payment.get_by_charge_id(charge).is_refunded
    finally:
        profile.delete_user_data(uid)
        with Store.engine.begin() as conn:
            conn.execute(PaymentTable.__table__.delete().where(PaymentTable.charge_id == charge))
            conn.execute(BillingAccountTable.__table__.delete().where(BillingAccountTable.user_id == uid))


def test_refund_before_finalize_blocks_new_anonymous_profile(monkeypatch, tmp_path):
    _assert_refund_before_finalize(monkeypatch, tmp_path, existing=False)


def test_refund_before_finalize_preserves_existing_profile_and_media(monkeypatch, tmp_path):
    _assert_refund_before_finalize(monkeypatch, tmp_path, existing=True)
