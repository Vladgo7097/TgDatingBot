"""Financial crash recovery and data-boundary regressions; local test DB only."""

from datetime import timedelta
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from uuid import uuid4

import pytest
import asyncio
from unittest.mock import AsyncMock
from sqlalchemy import delete, select, update

from store import Store
from store import payment_logic
from store.models import (
    AnonAccessTable, AutoSubscriptionTable, BillingAccountTable, OutboxTable,
    PaymentTable, PurchaseOrderTable, UsersTable,
)
from store.repositories import UsersRepository
from telegram.user.handlers.profile import delete_user_data
from utilits.dt import utc_now
from telegram.user.handlers import subscription
from telegram.user.states.profile import ProfileStates

UID = 969000000071


@pytest.fixture
def payer():
    def clear():
        delete_user_data(UID)
        with Store.engine.begin() as conn:
            for model in (PaymentTable, AutoSubscriptionTable, BillingAccountTable, PurchaseOrderTable, AnonAccessTable):
                conn.execute(delete(model).where(model.user_id == UID))
            conn.execute(delete(OutboxTable).where(OutboxTable.entity_id == UID))
    clear()
    yield UID
    clear()


def pay(uid, *, kind="sub", days=30, charge=None, payload=None):
    charge = charge or uuid4().hex
    Store.payment.register_stars(user_id=uid, charge_id=charge, payment_type=kind,
                                 payload=payload or f"test:{uuid4().hex}", amount=100,
                                 currency="XTR", plan_id=None if kind == "anon" else days)
    return Store.payment.get_by_charge_id(charge)


def test_grant_failure_rolls_back_ledger_and_can_be_retried(payer, monkeypatch):
    charge = uuid4().hex
    original = payment_logic.record

    def fail(*args, **kwargs):
        raise RuntimeError("commit-time analytics failure")

    monkeypatch.setattr(payment_logic, "record", fail)
    with pytest.raises(RuntimeError):
        pay(payer, kind="anon", charge=charge)
    assert Store.payment.get_by_charge_id(charge) is None
    assert not Store.anon_access.has(payer)
    monkeypatch.setattr(payment_logic, "record", original)
    assert pay(payer, kind="anon", charge=charge).is_applied
    assert Store.anon_access.has(payer)


def test_new_payer_anon_survives_without_profile(payer):
    assert Store.user.get_by_user_id(payer) is None
    payment = pay(payer, kind="anon")
    assert payment.is_applied and Store.anon_access.has(payer)
    assert Store.user.get_by_user_id(payer) is None


def test_ai_claim_has_only_one_concurrent_winner(payer):
    Store.user.create(user_id=payer, name="Test", age=30, city="X", sex=False,
                      text="t", expire_subscription_date=utc_now())
    complaint_id = Store.complaint.create(user_id=payer, user_message_id=1,
                                          complaint_type=1, ai_status="pending")
    with ThreadPoolExecutor(max_workers=2) as executor:
        outcomes = list(executor.map(lambda _: Store.complaint.mark_ai_processing(complaint_id), range(2)))
    assert sorted(outcomes) == [False, True]
    assert Store.complaint.get(complaint_id).ai_attempts == 1


def test_order_price_is_immutable_across_tariff_change(payer):
    payload = Store.payment.create_order(payer, "sub", 7, 100)
    assert Store.payment.validate_order(payload, payer, 100, "XTR")
    assert not Store.payment.validate_order(payload, payer, 101, "XTR")
    assert not Store.payment.validate_order(payload, payer, 100, "USD")
    with pytest.raises(ValueError):
        Store.payment.register_stars(user_id=payer, charge_id=uuid4().hex,
                                    payment_type="sub", payload=payload,
                                    amount=101, currency="XTR", plan_id=7)
    payment = pay(payer, days=7, payload=payload)
    assert payment.credited_days == 7


def test_refund_one_purchase_preserves_other_purchase(payer):
    first = pay(payer, days=7)
    second = pay(payer, days=30)
    Store.payment.mark_refunded(first.id)
    with Store.engine.connect() as conn:
        expiry = conn.scalar(select(BillingAccountTable.expires_at).where(BillingAccountTable.user_id == payer))
    assert expiry >= second.applied_at + timedelta(days=30)
    assert expiry < second.applied_at + timedelta(days=31)
    Store.payment.mark_refunded(first.id)
    with Store.engine.connect() as conn:
        assert conn.scalar(select(BillingAccountTable.expires_at).where(BillingAccountTable.user_id == payer)) == expiry


def test_refund_older_anon_does_not_revoke_newer_purchase(payer):
    first = pay(payer, kind="anon")
    second = pay(payer, kind="anon")
    Store.payment.mark_refunded(first.id)
    assert Store.anon_access.has(payer)
    Store.payment.mark_refunded(second.id)
    assert not Store.anon_access.has(payer)


def test_financial_records_and_auto_contract_survive_profile_delete(payer):
    Store.user.create(user_id=payer, name="Test", age=30, city="X", sex=False,
                      text="t", expire_subscription_date=utc_now())
    automatic = pay(payer, kind="sub_auto")
    pay(payer, kind="anon")
    delete_user_data(payer)
    assert Store.payment.get(automatic.id) is not None
    assert Store.payment.active_subscription_charge_ids(payer) == [automatic.charge_id]
    assert not Store.anon_access.has(payer)
    Store.payment.mark_subscription_cancelled(payer, automatic.charge_id)
    assert Store.payment.active_subscription_charge_ids(payer) == []


def test_latest_refund_uses_entire_ledger(payer):
    with Store.engine.begin() as conn:
        conn.execute(PaymentTable.__table__.insert(), [dict(
            user_id=payer, invoice_id=970000000000 + i, payment_type="anon",
            payload="test", amount=100, currency="XTR", status=1,
            is_applied=True, charge_id=f"test-bulk-{payer}-{i}", is_refunded=False,
        ) for i in range(1002)])
    assert Store.payment.latest_refundable(payer).charge_id == f"test-bulk-{payer}-1001"


def test_outbox_recovers_expired_claim_and_ignores_stale_ack(payer):
    event_id = Store.outbox.enqueue(payer, "delete")
    with Store.engine.begin() as conn:
        conn.execute(update(OutboxTable).where(OutboxTable.id == event_id).values(
            status="processing", lease_token="old", lease_until=utc_now() - timedelta(seconds=1), attempts=9,
        ))
    events = Store.outbox.claim_batch(10000)
    event = next(row for row in events if row.id == event_id)
    Store.outbox.mark_done(event_id, lease_token="old")
    assert Store.outbox.get(event_id).status == "processing"
    Store.outbox.mark_failed(event_id, "ES down", lease_token=event.lease_token)
    row = Store.outbox.get(event_id)
    assert row.status == "pending" and row.retry_at > utc_now()
    # Release other rows claimed by the test without changing their attempts.
    with Store.engine.begin() as conn:
        conn.execute(update(OutboxTable).where(OutboxTable.id.in_([row.id for row in events])).values(
            status="pending", lease_until=None, lease_token=None,
        ))


def test_user_cache_expires_and_bounds_reverse_index():
    repository = UsersRepository(None)
    repository._MAX_CACHE = 2
    for i in range(10):
        repository._remember(i, SimpleNamespace(id=i, user_id=i), 0)
    assert len(repository._cache) == len(repository._id_to_user_id) == 2
    repository._prune_cache(100)
    assert not repository._cache and not repository._id_to_user_id


def test_mapping_rebuild_populates_before_alias_switch(payer, monkeypatch):
    from store.elastic import indexer

    calls = []
    published = []
    user = SimpleNamespace(user_id=payer, name="Test", age=30, city="X", sex=False,
                           text="t", is_enabled=True, is_approved=True, profile_version=1)

    class Snapshot:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def scalars(self, query):
            return iter([user])

    class Indices:
        def exists(self, **kwargs):
            return True

        def get_mapping(self, **kwargs):
            return {indexer.ELASTIC_INDEX: {"mappings": {"properties": {"user_id": {"type": "text"}}}}}

        def create(self, **kwargs):
            calls.append("create")

        def refresh(self, **kwargs):
            calls.append("refresh")

        def exists_alias(self, **kwargs):
            return False

        def update_aliases(self, *, actions):
            assert calls == ["create", "index", "refresh"]
            assert actions[-1]["add"]["alias"] == indexer.ELASTIC_INDEX
            published.append(actions)

        def delete(self, **kwargs):
            raise AssertionError("must not delete the original index before publishing")

    fake = SimpleNamespace(indices=Indices(), index=lambda **kwargs: calls.append("index"))
    monkeypatch.setattr(indexer, "get_client", lambda: fake)
    monkeypatch.setattr(indexer, "Session", lambda **kwargs: Snapshot())
    monkeypatch.setattr(indexer, "_last_index_check", 0)
    indexer.ensure_index()
    assert published


def test_incoming_likes_skip_answered_rows_before_limit(payer):
    peers = [payer + 1 + i for i in range(35)]
    try:
        Store.user.create(user_id=payer, name="Viewer", age=30, city="X", sex=False,
                          text="t", expire_subscription_date=utc_now(), is_approved=True, is_enabled=True)
        for i, peer in enumerate(peers):
            Store.user.create(user_id=peer, name="Peer", age=30, city="X", sex=False,
                              text="t", expire_subscription_date=utc_now(), is_approved=True,
                              is_enabled=True, consent_version=1)
            Store.swipe.create(user_id=peer, target_user_id=payer, target_version=1,
                                target_consent_version=1, action=1,
                                created_at=utc_now() + timedelta(seconds=i))
            if i:
                Store.swipe.create(user_id=payer, target_user_id=peer, target_version=1,
                                    target_consent_version=1, action=0)
        candidates = Store.swipe.incoming_like_candidates(payer, limit=30)
        assert [row.user_id for row in candidates] == [peers[0]]
    finally:
        for peer in peers:
            delete_user_data(peer)


class AnonymousState:
    def __init__(self, token, *, edit=False):
        self.current = ProfileStates.waiting_anon_terms.state
        self.data = {"step_token": token}
        if edit:
            self.data.update(edit_mode=True, edit_field="publish_type")
        self.fail_transition = False

    async def get_state(self):
        return self.current

    async def get_data(self):
        return dict(self.data)

    async def update_data(self, **fields):
        self.data.update(fields)

    async def set_state(self, state):
        if self.fail_transition:
            self.fail_transition = False
            raise RuntimeError("FSM write unavailable after payment commit")
        self.current = state.state

    async def clear(self):
        self.current, self.data = None, {}


def anon_receipt(payer, *, edit=False):
    payload = Store.payment.create_order(payer, "anon", None, 100)
    token, charge = uuid4().hex, uuid4().hex
    assert Store.payment.bind_anonymous_operation(payer, payload, token)
    message = SimpleNamespace(
        from_user=SimpleNamespace(id=payer), bot=SimpleNamespace(), answer=AsyncMock(),
        successful_payment=SimpleNamespace(
            invoice_payload=payload, currency="XTR", total_amount=100,
            telegram_payment_charge_id=charge,
        ),
    )
    return message, AnonymousState(token, edit=edit)


def test_duplicate_anon_recovers_crash_after_grant_before_photo_step(payer):
    message, state = anon_receipt(payer)
    state.fail_transition = True
    with pytest.raises(RuntimeError):
        asyncio.run(subscription.successful_payment(message, state))
    charge = message.successful_payment.telegram_payment_charge_id
    assert Store.payment.get_by_charge_id(charge).is_applied
    assert Store.anon_access.has(payer)
    asyncio.run(subscription.successful_payment(message, state))
    assert state.current == ProfileStates.waiting_photo.state
    assert state.data["anonymous_charge_id"] == charge
    assert Store.payment.get_by_charge_id(charge).anon_operation_completed
    assert Store.payment.count(charge_id=charge) == 1
    # Completed receipt cannot move a later step, even with an old token.
    state.current = ProfileStates.waiting_city.state
    state.data["city"] = "Chosen city"
    asyncio.run(subscription.successful_payment(message, state))
    assert state.current == ProfileStates.waiting_city.state
    assert state.data["city"] == "Chosen city"


def test_duplicate_anon_recovers_after_photo_state_before_completion_marker(payer, monkeypatch):
    message, state = anon_receipt(payer)
    original = Store.payment.complete_anonymous_operation

    def fail(*args):
        raise RuntimeError("crash after FSM transition")

    monkeypatch.setattr(Store.payment, "complete_anonymous_operation", fail)
    with pytest.raises(RuntimeError):
        asyncio.run(subscription.successful_payment(message, state))
    assert state.current == ProfileStates.waiting_photo.state
    monkeypatch.setattr(Store.payment, "complete_anonymous_operation", original)
    asyncio.run(subscription.successful_payment(message, state))
    payment = Store.payment.get_by_charge_id(message.successful_payment.telegram_payment_charge_id)
    assert payment.anon_operation_completed
    before = dict(state.data)
    asyncio.run(subscription.successful_payment(message, state))
    assert state.current == ProfileStates.waiting_photo.state
    assert state.data == before


def test_duplicate_anon_edit_recovers_before_profile_mutation(payer, monkeypatch):
    Store.user.create(user_id=payer, name="Test", age=30, city="X", sex=False,
                      text="t", expire_subscription_date=utc_now(), is_anonymous=False)
    message, state = anon_receipt(payer, edit=True)
    original = Store.payment.apply_anonymous_profile
    monkeypatch.setattr(subscription, "send_profile", AsyncMock())

    def fail(*args):
        raise RuntimeError("crash before profile update")

    monkeypatch.setattr(Store.payment, "apply_anonymous_profile", fail)
    with pytest.raises(RuntimeError):
        asyncio.run(subscription.successful_payment(message, state))
    assert Store.anon_access.has(payer)
    assert not Store.user.get_by_user_id(payer).is_anonymous
    monkeypatch.setattr(Store.payment, "apply_anonymous_profile", original)
    asyncio.run(subscription.successful_payment(message, state))
    assert Store.user.get_by_user_id(payer).is_anonymous
    assert state.current is None
    payment = Store.payment.get_by_charge_id(message.successful_payment.telegram_payment_charge_id)
    assert payment.anon_operation_completed
    # Deliberate public choice must survive even a replay in the old exact edit.
    Store.user.update(Store.user.get_by_user_id(payer).id, is_anonymous=False)
    state = AnonymousState(Store.payment.get_order(payment.payload).anon_step_token, edit=True)
    asyncio.run(subscription.successful_payment(message, state))
    assert not Store.user.get_by_user_id(payer).is_anonymous


@pytest.mark.parametrize("scenario", ["refunded", "newer_grant", "foreign_edit", "new_step", "registered"])
def test_anon_replay_cannot_apply_stale_or_unrelated_operation(payer, scenario):
    message, state = anon_receipt(payer)
    receipt = message.successful_payment
    payment = pay(payer, kind="anon", charge=receipt.telegram_payment_charge_id, payload=receipt.invoice_payload)
    if scenario == "refunded":
        Store.payment.mark_refunded(payment.id)
    elif scenario == "newer_grant":
        pay(payer, kind="anon")
    elif scenario == "foreign_edit":
        state.data.update(edit_mode=True, edit_field="city")
    elif scenario == "new_step":
        state.data["step_token"] = uuid4().hex
    elif scenario == "registered":
        Store.user.create(user_id=payer, name="Test", age=30, city="X", sex=False,
                          text="t", expire_subscription_date=utc_now(), is_anonymous=False)
    before = dict(state.data)
    asyncio.run(subscription.successful_payment(message, state))
    assert state.current == ProfileStates.waiting_anon_terms.state
    assert state.data == before
    assert not Store.payment.get(payment.id).anon_operation_completed


def test_apply_anonymous_profile_excludes_refund_and_old_or_foreign_charge(payer):
    Store.user.create(user_id=payer, name="Test", age=30, city="X", sex=False,
                      text="t", expire_subscription_date=utc_now(), is_anonymous=False)
    message, state = anon_receipt(payer, edit=True)
    receipt, token = message.successful_payment, state.data["step_token"]
    payment = pay(payer, kind="anon", charge=receipt.telegram_payment_charge_id, payload=receipt.invoice_payload)
    assert not Store.payment.apply_anonymous_profile(payer + 1, payment.charge_id, token)
    assert not Store.payment.apply_anonymous_profile(payer, payment.charge_id, "unrelated-step")
    Store.payment.mark_refunded(payment.id)
    assert not Store.payment.apply_anonymous_profile(payer, payment.charge_id, token)
    assert not Store.user.get_by_user_id(payer).is_anonymous


def test_anon_apply_and_refund_leave_public_profile_in_either_commit_order(payer):
    Store.user.create(user_id=payer, name="Test", age=30, city="X", sex=False,
                      text="t", expire_subscription_date=utc_now(), is_anonymous=False)
    message, state = anon_receipt(payer, edit=True)
    receipt, token = message.successful_payment, state.data["step_token"]
    payment = pay(payer, kind="anon", charge=receipt.telegram_payment_charge_id, payload=receipt.invoice_payload)
    with ThreadPoolExecutor(max_workers=2) as executor:
        applied = executor.submit(Store.payment.apply_anonymous_profile, payer, payment.charge_id, token)
        refunded = executor.submit(Store.payment.mark_refunded, payment.id)
        applied.result()
        refunded.result()
    assert Store.payment.get(payment.id).is_refunded
    assert not Store.anon_access.has(payer)
    assert not Store.user.get_by_user_id(payer).is_anonymous
    assert not Store.payment.apply_anonymous_profile(payer, payment.charge_id, token)


def test_checkout_binds_anon_receipt_to_the_current_fsm_step(payer):
    message, state = anon_receipt(payer)
    # A second invoice begins unbound. The checkout handler binds its current token.
    payload = Store.payment.create_order(payer, "anon", None, 100)
    query = SimpleNamespace(invoice_payload=payload, from_user=message.from_user,
                            currency="XTR", total_amount=100, answer=AsyncMock())
    asyncio.run(subscription.pre_checkout(query, state))
    assert query.answer.await_args.kwargs["ok"]
    assert Store.payment.get_order(payload).anon_step_token == state.data["step_token"]
    assert not Store.payment.bind_anonymous_operation(payer, payload, "replacement-token")
