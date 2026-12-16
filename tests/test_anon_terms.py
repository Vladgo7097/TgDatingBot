import asyncio
from types import SimpleNamespace

import config
import telegram.user.handlers.profile as profile_module
from store import Store
from telegram.user.handlers.profile import cb_profile_edit_menu, delete_user_data
from telegram.user.keyboards.profile import anon_terms_keyboard
from telegram.user.keyboards.profile_menu import profile_edit_menu
from utilits.dt import utc_now

UID = 970000000001


def test_anon_terms_keyboard():
    buttons = [
        button
        for row in anon_terms_keyboard().inline_keyboard
        for button in row
    ]
    data = {button.callback_data: button.icon_custom_emoji_id for button in buttons}
    assert data["user:createprofile:anon_accept"] == "5411126895620167819"
    assert data["user:createprofile:anon_cancel"] == "5411532233158726966"


def test_edit_menu_has_publish_type_button():
    data = [
        button.callback_data
        for row in profile_edit_menu().inline_keyboard
        for button in row
    ]
    assert "user:profile_edit:publish_type" in data


def test_switch_anonymous_to_open(monkeypatch):
    monkeypatch.setattr(profile_module, "CallbackQuery", SimpleNamespace)

    async def noop(*args, **kwargs):
        return None

    monkeypatch.setattr(profile_module, "_finalize_profile_edit", noop)

    class State:
        async def get_state(self):
            return None

        async def update_data(self, **kwargs):
            return None

    try:
        Store.user.create(
            user_id=UID, name="Anon", age=30, city="X", sex=False,
            text="t", is_anonymous=True, is_approved=True,
            moderation_status="approved", is_enabled=True,
            profile_version=1, consent_version=1,
            expire_subscription_date=utc_now(),
        )
        callback = SimpleNamespace(
            data="user:profile_edit:publish_type",
            from_user=SimpleNamespace(id=UID),
            answer=noop,
            message=SimpleNamespace(answer=noop),
            bot=SimpleNamespace(send_photo=noop),
        )
        asyncio.run(cb_profile_edit_menu(callback, State()))
        assert Store.user.get_by_user_id(UID).is_anonymous is False
    finally:
        delete_user_data(UID)


def test_switch_open_to_anonymous_with_entitlement(monkeypatch):
    monkeypatch.setattr(profile_module, "CallbackQuery", SimpleNamespace)

    async def noop(*args, **kwargs):
        return None

    monkeypatch.setattr(profile_module, "send_profile", noop)

    class State:
        def __init__(self):
            self.state = "ProfileStates:waiting_anon_terms"
            self.cleared = False

        async def get_state(self):
            return self.state

        async def get_data(self):
            return {"edit_mode": True, "edit_field": "publish_type",
                    "step_token": "current", "step_state": self.state}

        async def clear(self):
            self.cleared = True

        async def update_data(self, **kwargs):
            return None

    try:
        Store.user.create(
            user_id=UID, name="Open", age=30, city="X", sex=False,
            text="t", is_anonymous=False, is_approved=True,
            moderation_status="approved", is_enabled=True,
            profile_version=1, consent_version=1,
            expire_subscription_date=utc_now(),
        )
        Store.anon_access.grant(UID, "charge_switch")
        update = SimpleNamespace(
            data="user:createprofile:anon_accept:current",
            from_user=SimpleNamespace(id=UID),
            answer=noop,
            message=SimpleNamespace(edit_reply_markup=noop, answer=noop),
            bot=SimpleNamespace(send_message=noop),
        )
        state = State()
        asyncio.run(profile_module.st_profile_states(update, state))
        assert Store.user.get_by_user_id(UID).is_anonymous is True
        assert state.cleared is True
    finally:
        Store.anon_access.revoke(UID)
        delete_user_data(UID)


def test_owner_anon_publication_is_free(monkeypatch):
    owner = config.LIST_ADMIN_USER_ID[0] if isinstance(config.LIST_ADMIN_USER_ID, list) else config.LIST_ADMIN_USER_ID
    monkeypatch.setattr(profile_module, "CallbackQuery", SimpleNamespace)

    async def noop(*args, **kwargs):
        return None

    calls = {"invoice": 0, "message": 0}

    async def send_invoice(**kwargs):
        calls["invoice"] += 1

    async def send_message(**kwargs):
        calls["message"] += 1

    class State:
        def __init__(self):
            self.state = "ProfileStates:waiting_anon_terms"
            self.data = {"step_token": "current", "step_state": self.state}

        async def get_state(self):
            return self.state

        async def get_data(self):
            return dict(self.data)

        async def update_data(self, **kwargs):
            self.data.update(kwargs)

        async def set_state(self, state=None):
            self.state = state.state if state else None

    try:
        update = SimpleNamespace(
            data="user:createprofile:anon_accept:current",
            from_user=SimpleNamespace(id=owner),
            answer=noop,
            message=SimpleNamespace(edit_reply_markup=noop, answer=noop),
            bot=SimpleNamespace(send_message=send_message, send_invoice=send_invoice),
        )
        asyncio.run(profile_module.st_profile_states(update, State()))
        assert calls["invoice"] == 0
        assert Store.anon_access.has(owner) is True
    finally:
        Store.anon_access.revoke(owner)


def test_first_anon_accept_sends_invoice(monkeypatch):
    monkeypatch.setattr(profile_module, "CallbackQuery", SimpleNamespace)

    async def noop(*args, **kwargs):
        return None

    calls = {"invoice": 0, "message": 0}

    async def send_invoice(**kwargs):
        assert kwargs["currency"] == "XTR"
        order = Store.payment.get_order(kwargs["payload"])
        assert order.user_id == UID and order.payment_type == "anon"
        assert order.amount == kwargs["prices"][0].amount
        assert kwargs["reply_markup"].inline_keyboard[0][0].pay is True
        calls["invoice"] += 1

    async def send_message(**kwargs):
        keyboard = kwargs.get("reply_markup")
        assert keyboard is None or all(
            not button.pay for row in keyboard.inline_keyboard for button in row
        ), "Telegram rejects pay buttons outside invoices"
        calls["message"] += 1

    class State:
        async def get_state(self):
            return "ProfileStates:waiting_anon_terms"

        async def get_data(self):
            return {"step_token": "current", "step_state": "ProfileStates:waiting_anon_terms"}

        async def update_data(self, **kwargs):
            return None

        async def set_state(self, state=None):
            return None

    try:
        update = SimpleNamespace(
            data="user:createprofile:anon_accept:current",
            from_user=SimpleNamespace(id=UID),
            answer=noop,
            message=SimpleNamespace(edit_reply_markup=noop, answer=noop),
            bot=SimpleNamespace(send_message=send_message, send_invoice=send_invoice),
        )
        asyncio.run(profile_module.st_profile_states(update, State()))
        assert calls["invoice"] == 1
        assert calls["message"] == 1
    finally:
        Store.anon_access.revoke(UID)
        delete_user_data(UID)


def test_payment_switches_profile_to_anonymous(monkeypatch):
    from telegram.user.handlers.subscription import successful_payment

    charge = "charge_switch_payment"
    answers = []

    async def answer(text=None, **kwargs):
        answers.append(text)

    class State:
        async def get_state(self):
            return "ProfileStates:waiting_anon_terms"

        async def get_data(self):
            return {"edit_mode": True, "edit_field": "publish_type", "step_token": "current"}

        async def clear(self):
            return None

    try:
        from telegram.user.handlers import subscription

        def apply_anonymous_profile(user_id, charge_id, token):
            Store.anon_access.grant(user_id, charge_id)
            Store.user.update(Store.user.get_by_user_id(user_id).id, is_anonymous=True)
            return True

        monkeypatch.setattr(subscription.Store.payment, "anonymous_operation_status",
                            lambda *args, **kwargs: "pending", raising=False)
        monkeypatch.setattr(subscription.Store.payment, "apply_anonymous_profile",
                            apply_anonymous_profile, raising=False)
        async def send_profile(*args, **kwargs):
            return None
        monkeypatch.setattr(subscription, "send_profile", send_profile)
        Store.user.create(
            user_id=UID, name="Open", age=30, city="X", sex=False,
            text="t", is_anonymous=False, is_approved=True,
            moderation_status="approved", is_enabled=True,
            profile_version=1, consent_version=1,
            expire_subscription_date=utc_now(),
        )
        message = SimpleNamespace(
            from_user=SimpleNamespace(id=UID),
            successful_payment=SimpleNamespace(
                invoice_payload=f"anon:{UID}",
                currency="XTR",
                total_amount=100,
                telegram_payment_charge_id=charge,
            ),
            answer=answer,
            bot=SimpleNamespace(),
        )
        asyncio.run(successful_payment(message, State()))
        assert Store.anon_access.has(UID) is True
        assert Store.user.get_by_user_id(UID).is_anonymous is True
        assert Store.payment.get_by_charge_id(charge) is not None
    finally:
        with Store.engine.begin() as conn:
            conn.execute(
                __import__("sqlalchemy").text(
                    'DELETE FROM "Payments" WHERE charge_id = :charge'
                ),
                {"charge": charge},
            )
        Store.anon_access.revoke(UID)
        delete_user_data(UID)


def test_refund_revokes_anon_access():
    from telegram.admin.handlers.admins import cmd_refund

    charge = "charge_refund_anon"
    answers = []

    async def answer(text=None, **kwargs):
        answers.append(text)

    async def refund_star_payment(user_id, charge_id):
        return True

    try:
        Store.user.create(
            user_id=UID, name="Anon", age=30, city="X", sex=False,
            text="t", is_anonymous=True, is_approved=True,
            moderation_status="approved", is_enabled=True,
            profile_version=1, consent_version=1,
            expire_subscription_date=utc_now(),
        )
        Store.payment.register_stars(
            user_id=UID, charge_id=charge, payment_type="anon",
            payload=f"anon:{UID}", amount=100, currency="XTR", plan_id=None,
        )
        Store.anon_access.grant(UID, charge)
        assert Store.anon_access.has(UID) is True

        message = SimpleNamespace(
            text=f"/refund {UID}",
            from_user=SimpleNamespace(id=config.LIST_ADMIN_USER_ID[0]),
            bot=SimpleNamespace(refund_star_payment=refund_star_payment),
            answer=answer,
        )
        asyncio.run(cmd_refund(message))
        assert Store.anon_access.has(UID) is False
        assert Store.payment.get_by_charge_id(charge).is_refunded is True
        assert Store.user.get_by_user_id(UID).is_anonymous is False
    finally:
        with Store.engine.begin() as conn:
            conn.execute(
                __import__("sqlalchemy").text(
                    'DELETE FROM "Payments" WHERE charge_id = :charge'
                ),
                {"charge": charge},
            )
        Store.anon_access.revoke(UID)
        delete_user_data(UID)


def test_anon_access_revoked_on_profile_deletion():
    try:
        Store.user.create(
            user_id=UID, name="Anon", age=30, city="X", sex=False,
            text="t", is_anonymous=True, is_approved=True,
            moderation_status="approved", is_enabled=True,
            profile_version=1, consent_version=1,
            expire_subscription_date=utc_now(),
        )
        Store.anon_access.grant(UID, "charge_test")
        assert Store.anon_access.has(UID) is True

        delete_user_data(UID)
        assert Store.anon_access.has(UID) is False
    finally:
        Store.anon_access.revoke(UID)
        delete_user_data(UID)
