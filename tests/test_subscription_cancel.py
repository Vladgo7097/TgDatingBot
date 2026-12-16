import asyncio
from datetime import timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4

from aiogram.types import Chat, Message, SuccessfulPayment, User
from sqlalchemy import delete

from store import Store
from store.models import AutoSubscriptionTable, BillingAccountTable, PaymentTable, PurchaseOrderTable
from telegram.user.handlers.profile import delete_user_data
from telegram.user.handlers.subscription import cmd_cancel_subscription, successful_payment
from utilits.dt import utc_now

UID = 777777783


def _clean():
    delete_user_data(UID)
    with Store.engine.begin() as conn:
        for model in (PaymentTable, AutoSubscriptionTable, PurchaseOrderTable, BillingAccountTable):
            conn.execute(delete(model).where(model.user_id == UID))


def _setup(expiry):
    _clean()
    Store.user.create(
        user_id=UID, name="Тест", age=30, city="X", sex=False, text="t",
        is_approved=True, moderation_status="approved", is_enabled=True,
        profile_version=1, consent_version=1, expire_subscription_date=expiry,
        subscription_plan=30,
    )


def test_cancel_keeps_paid_period_after_unrelated_purchase():
    expiry = utc_now() + timedelta(days=7)
    try:
        _setup(expiry)
        charge = uuid4().hex
        Store.payment.register_stars(user_id=UID, charge_id=charge, payment_type="sub_auto",
                                     payload=f"sub_auto:{UID}", amount=100, currency="XTR", plan_id=30)
        Store.payment.register_stars(user_id=UID, charge_id=uuid4().hex, payment_type="anon",
                                     payload=f"anon:{UID}", amount=100, currency="XTR", plan_id=None)
        paid_expiry = Store.user.get_by_user_id(UID).expire_subscription_date
        calls = []

        async def cancel(user_id, charge_id, value):
            calls.append((user_id, charge_id, value))
            return True

        async def answer(*args, **kwargs):
            pass

        asyncio.run(cmd_cancel_subscription(SimpleNamespace(
            from_user=SimpleNamespace(id=UID), bot=SimpleNamespace(edit_user_star_subscription=cancel), answer=answer,
        )))
        assert calls == [(UID, charge, True)]
        assert Store.user.get_by_user_id(UID).expire_subscription_date == paid_expiry
        assert Store.payment.active_subscription_charge_ids(UID) == []
    finally:
        _clean()


def test_real_recurring_successful_payment_extends_once(monkeypatch):
    expiry = utc_now() + timedelta(days=1)
    try:
        _setup(expiry)
        payload = Store.payment.create_order(UID, "sub_auto", 30, 100)
        charge = uuid4().hex
        message = Message(
            message_id=10, date=utc_now(), chat=Chat(id=UID, type="private"),
            from_user=User(id=UID, is_bot=False, first_name="Test"),
            successful_payment=SuccessfulPayment(
                currency="XTR", total_amount=100, invoice_payload=payload,
                telegram_payment_charge_id=charge, provider_payment_charge_id="",
                is_recurring=True, is_first_recurring=True,
                subscription_expiration_date=int(
                    (utc_now() + timedelta(days=30)).replace(tzinfo=timezone.utc).timestamp()
                ),
            ),
        )

        async def answer(*args, **kwargs):
            pass

        monkeypatch.setattr(Message, "answer", answer)
        asyncio.run(successful_payment(message, None))
        first = Store.user.get_by_user_id(UID).expire_subscription_date
        asyncio.run(successful_payment(message, None))
        assert first >= expiry + timedelta(days=30)
        assert Store.user.get_by_user_id(UID).expire_subscription_date == first
        assert Store.payment.active_subscription_charge_ids(UID) == [charge]
    finally:
        _clean()
