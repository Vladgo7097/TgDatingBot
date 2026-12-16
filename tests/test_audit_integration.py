"""Regression checks for boundaries between routing, FSM and middleware."""

import asyncio
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from aiogram import Bot, Dispatcher, F, Router
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import Chat, Message, SuccessfulPayment, Update, User

from store import Store
from telegram.middlewares.rate_limit import RateLimitMiddleware
from telegram.user.filters.profile_states import InAnyProfileState
from telegram.user.states.profile import ProfileStates


def test_paid_service_update_reaches_payment_route_during_profile_and_rate_limit(
    monkeypatch,
):
    """An already paid update must survive both user-flow boundaries."""
    rate_checks = []

    def exhausted_limit(*args):
        rate_checks.append(args)
        return 1000

    monkeypatch.setattr(Store.rate_limit, "hit", exhausted_limit)

    async def scenario():
        bot = Bot("000000:TEST_TOKEN_ONLY")
        storage = MemoryStorage()
        dispatcher = Dispatcher(storage=storage)
        router = Router()
        received = []

        async def profile_handler(message: Message):
            received.append("profile")

        async def payment_handler(message: Message):
            received.append(message.successful_payment.telegram_payment_charge_id)

        # Put the profile filter first to exercise its service-message exclusion.
        router.message.register(profile_handler, InAnyProfileState())
        router.message.register(payment_handler, F.successful_payment)
        dispatcher.message.middleware(RateLimitMiddleware(limit=1))
        dispatcher.include_router(router)
        state = dispatcher.fsm.get_context(bot=bot, chat_id=902001, user_id=902001)
        await state.set_state(ProfileStates.waiting_photo)
        update = Update(
            update_id=902001,
            message=Message(
                message_id=1,
                date=datetime.now(timezone.utc),
                chat=Chat(id=902001, type="private"),
                from_user=User(id=902001, is_bot=False, first_name="Payment test"),
                successful_payment=SuccessfulPayment(
                    currency="XTR",
                    total_amount=250,
                    invoice_payload="sub:30:902001",
                    telegram_payment_charge_id="audit-routing-charge",
                    provider_payment_charge_id="",
                ),
            ),
        )
        try:
            await dispatcher.feed_update(bot, update)
            assert received == ["audit-routing-charge"]
            assert await state.get_state() == ProfileStates.waiting_photo.state
            assert rate_checks == [], "Paid service events must bypass rate accounting"
        finally:
            await storage.close()
            await bot.session.close()

    asyncio.run(scenario())


def test_profile_delete_after_one_off_purchase_does_not_cancel_a_subscription(monkeypatch):
    from telegram.user.handlers import profile

    store = Mock()
    store.user.get_by_user_id.return_value = SimpleNamespace(
        last_star_payment_type="sub", last_star_charge_id="one-off-charge",
    )
    store.payment.active_subscription_charge_ids.return_value = []
    monkeypatch.setattr(profile, "Store", store)
    delete = Mock()
    monkeypatch.setattr(profile, "delete_user_data", delete)
    callback = SimpleNamespace(
        from_user=SimpleNamespace(id=902002), bot=AsyncMock(), answer=AsyncMock(),
        message=SimpleNamespace(answer=AsyncMock(), delete=AsyncMock()),
    )
    state = AsyncMock()
    asyncio.run(profile.cb_profile_delete_confirm(callback, state))
    callback.bot.edit_user_star_subscription.assert_not_awaited()
    delete.assert_called_once_with(902002)
    state.clear.assert_awaited_once()


@pytest.mark.parametrize("cancelled", [False, True])
def test_profile_deletion_requires_confirmed_auto_cancellation(monkeypatch, cancelled):
    from telegram.user.handlers import profile

    store = Mock()
    store.user.get_by_user_id.return_value = SimpleNamespace(
        last_star_payment_type="anon", last_star_charge_id="unrelated-charge",
    )
    store.payment.active_subscription_charge_ids.return_value = ["original-auto-charge"]
    monkeypatch.setattr(profile, "Store", store)
    delete = Mock()
    monkeypatch.setattr(profile, "delete_user_data", delete)
    callback = SimpleNamespace(
        from_user=SimpleNamespace(id=902003), bot=AsyncMock(), answer=AsyncMock(),
        message=SimpleNamespace(answer=AsyncMock(), delete=AsyncMock()),
    )
    callback.bot.edit_user_star_subscription.return_value = cancelled
    state = AsyncMock()
    asyncio.run(profile.cb_profile_delete_confirm(callback, state))
    callback.bot.edit_user_star_subscription.assert_awaited_once_with(
        902003, "original-auto-charge", True,
    )
    if cancelled:
        store.payment.mark_subscription_cancelled.assert_called_once_with(
            902003, "original-auto-charge",
        )
        delete.assert_called_once_with(902003)
        state.clear.assert_awaited_once()
    else:
        store.payment.mark_subscription_cancelled.assert_not_called()
        delete.assert_not_called()
        state.clear.assert_not_awaited()
