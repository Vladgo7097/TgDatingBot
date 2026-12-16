import asyncio
from types import SimpleNamespace

import telegram.user.handlers.profile as profile_module
from store import Store
from telegram.user.handlers.profile import cb_profile_edit_menu
from telegram.user.keyboards.profile_menu import profile_edit_menu
from telegram.user.states.profile import ProfileStates
from utilits.dt import utc_now


def test_find_sex_step_transitions_to_name(monkeypatch):
    # В обработчике проверка isinstance(update, CallbackQuery) — подменяем её
    # на простой namespace, чтобы не поднимать реальный Telegram context
    monkeypatch.setattr(profile_module, "CallbackQuery", SimpleNamespace)

    state_data = {"step_token": "current", "step_state": ProfileStates.waiting_find_sex.state}

    class State:
        def __init__(self):
            self.state = ProfileStates.waiting_find_sex.state

        async def get_state(self):
            return self.state

        async def get_data(self):
            return dict(state_data)

        async def update_data(self, **kwargs):
            state_data.update(kwargs)

        async def set_state(self, state=None):
            self.state = state.state if state else None

    async def noop(*args, **kwargs):
        return None

    update = SimpleNamespace(
        data="user:createprofile:find_sex:male:current",
        from_user=SimpleNamespace(id=700200),
        answer=noop,
        message=SimpleNamespace(delete=noop),
        bot=SimpleNamespace(send_photo=noop),
    )

    state = State()
    asyncio.run(profile_module.st_profile_states(update, state))

    assert state_data["find_sex"] == "male"
    assert state.state == ProfileStates.waiting_name.state


def test_edit_menu_has_find_sex_button():
    data = [
        button.callback_data
        for row in profile_edit_menu().inline_keyboard
        for button in row
    ]
    assert "user:profile_edit:find_sex" in data


def test_edit_menu_starts_find_sex_flow(monkeypatch):
    monkeypatch.setattr(profile_module, "CallbackQuery", SimpleNamespace)
    uid = 940000000001
    Store.user.create(
        user_id=uid, name="Edit", age=30, city="X", sex=False,
        text="t", is_approved=True, moderation_status="approved",
        is_enabled=True, profile_version=1, consent_version=1,
        expire_subscription_date=utc_now(),
    )

    captured = {}

    async def fake_start_edit_flow(callback, state, **kwargs):
        captured.update(kwargs)

    async def noop(*args, **kwargs):
        return None

    monkeypatch.setattr(profile_module, "_start_edit_flow", fake_start_edit_flow)

    class State:
        async def get_state(self):
            return None

    callback = SimpleNamespace(
        data="user:profile_edit:find_sex",
        from_user=SimpleNamespace(id=uid),
        answer=noop,
        message=SimpleNamespace(delete=noop),
    )
    try:
        asyncio.run(cb_profile_edit_menu(callback, State()))
        assert captured["field"] == "find_sex"
        assert captured["next_state"] == ProfileStates.waiting_find_sex
    finally:
        from telegram.user.handlers.profile import delete_user_data

        delete_user_data(uid)
