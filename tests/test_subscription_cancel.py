import asyncio
from datetime import timedelta
from types import SimpleNamespace

from store import Store
from telegram.user.handlers.profile import delete_user_data
from telegram.user.handlers.subscription import subscription_updated
from utilits.dt import utc_now

UID = 777777783


def _message(state: str):
    async def answer(text=None, **kwargs):
        return None

    return SimpleNamespace(
        from_user=SimpleNamespace(id=UID),
        subscription=SimpleNamespace(invoice_payload=f"sub_auto:{UID}", state=state),
        answer=answer,
    )


def _setup(expiry):
    Store.user.create(
        user_id=UID, name="Тест", age=30, city="X", sex=False, text="t",
        is_approved=True, moderation_status="approved", is_enabled=True,
        profile_version=1, consent_version=1, expire_subscription_date=expiry,
        subscription_plan=30, last_star_payment_type="sub_auto",
    )


def test_cancel_keeps_paid_period():
    expiry = utc_now() + timedelta(days=7)
    try:
        _setup(expiry)
        asyncio.run(subscription_updated(_message("canceled")))
        user = Store.user.get_by_user_id(UID)
        assert user.expire_subscription_date == expiry
        assert user.subscription_plan == 30
    finally:
        delete_user_data(UID)


def test_renewal_extends_subscription():
    expiry = utc_now() + timedelta(days=1)
    try:
        _setup(expiry)
        asyncio.run(subscription_updated(_message("active")))
        user = Store.user.get_by_user_id(UID)
        assert user.expire_subscription_date > expiry
    finally:
        delete_user_data(UID)
