import asyncio
from types import SimpleNamespace
from datetime import timedelta
from sqlalchemy import delete

import config
from store import Store
from telegram.user.handlers.profile import delete_user_data
from telegram.user.handlers.subscription import successful_payment
from utilits.dt import utc_now
from store.models import AutoSubscriptionTable, BillingAccountTable, PaymentTable, PurchaseOrderTable

UID = 777777782
CHARGE = "stars_charge_test_001"


def _message(charge_id: str, amount: int, currency: str = "XTR"):
    async def answer(text=None, **kwargs):
        return None

    return SimpleNamespace(
        from_user=SimpleNamespace(id=UID),
        successful_payment=SimpleNamespace(
            invoice_payload=f"sub:30:{UID}",
            currency=currency,
            total_amount=amount,
            telegram_payment_charge_id=charge_id,
        ),
        answer=answer,
    )


async def _state():
    async def update_data(**kwargs):
        return None

    async def set_state(state=None):
        return None

    return SimpleNamespace(update_data=update_data, set_state=set_state)


def _setup():
    _clear_billing()
    Store.user.create(
        user_id=UID, name="Платёж", age=30, city="X", sex=False, text="t",
        is_approved=True, moderation_status="approved", is_enabled=True,
        profile_version=1, consent_version=1, expire_subscription_date=utc_now(),
    )


def _clear_billing():
    with Store.engine.begin() as conn:
        for model in (PaymentTable, AutoSubscriptionTable, PurchaseOrderTable, BillingAccountTable):
            conn.execute(delete(model).where(model.user_id == UID))


def test_charge_processed_once():
    price = config.SUBSCRIPTION_PRICE_30_DAYS
    try:
        _setup()
        state = asyncio.run(_state())
        asyncio.run(successful_payment(_message(CHARGE, price), state))
        first = Store.user.get_by_user_id(UID).expire_subscription_date
        assert first > utc_now() + timedelta(days=29)

        asyncio.run(successful_payment(_message(CHARGE, price), state))
        second = Store.user.get_by_user_id(UID).expire_subscription_date

        assert first == second
        assert len(Store.payment.list(charge_id=CHARGE)) == 1
    finally:
        delete_user_data(UID)
        _clear_billing()


def test_wrong_amount_does_not_activate():
    try:
        _setup()
        state = asyncio.run(_state())
        asyncio.run(
            successful_payment(
                _message("stars_charge_test_002", 1), state
            )
        )
        assert Store.payment.list(charge_id="stars_charge_test_002") == []
        assert Store.user.get_by_user_id(UID).expire_subscription_date <= utc_now()
    finally:
        delete_user_data(UID)
        _clear_billing()


def test_wrong_currency_does_not_activate():
    try:
        _setup()
        state = asyncio.run(_state())
        asyncio.run(
            successful_payment(
                _message("stars_charge_test_003", 250, "USD"), state
            )
        )
        assert Store.payment.list(charge_id="stars_charge_test_003") == []
    finally:
        delete_user_data(UID)
        _clear_billing()
