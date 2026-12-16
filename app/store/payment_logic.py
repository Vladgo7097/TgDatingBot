"""Transactional Stars ledger, independent of dating profiles."""

import uuid
from datetime import timedelta

from sqlalchemy import select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from store.analytics import record
from store.models import (
    AnonAccessTable, AutoSubscriptionTable, BillingAccountTable,
    OutboxTable, PaymentTable, PurchaseOrderTable, UsersTable,
)
from utilits.dt import utc_now


class PaymentOperations:
    def create_order(self, user_id, payment_type, plan_id, amount, *, payload=None):
        if payment_type not in ("sub", "sub_auto", "anon") or amount <= 0:
            raise ValueError("invalid order")
        if payment_type != "anon" and plan_id not in (3, 7, 30):
            raise ValueError("invalid plan")
        payload = payload or f"order:{uuid.uuid4().hex}"
        with self.engine.begin() as conn:
            conn.execute(insert(PurchaseOrderTable).values(
                payload=payload, user_id=user_id, payment_type=payment_type,
                plan_id=plan_id, amount=amount, currency="XTR",
            ).on_conflict_do_nothing(index_elements=["payload"]))
        return payload

    def get_order(self, payload):
        with Session(self.engine) as session:
            return session.scalar(select(PurchaseOrderTable).where(PurchaseOrderTable.payload == payload))

    def validate_order(self, payload, user_id, amount, currency):
        order = self.get_order(payload)
        return bool(order and order.user_id == user_id and order.amount == amount and order.currency == currency)

    def bind_anonymous_operation(self, user_id, payload, step_token):
        """Bind checkout to one registration/edit step; never replace its identity."""
        if not step_token:
            return False
        with self.engine.begin() as conn:
            return conn.execute(update(PurchaseOrderTable).where(
                PurchaseOrderTable.user_id == user_id,
                PurchaseOrderTable.payload == payload,
                PurchaseOrderTable.payment_type == "anon",
                (PurchaseOrderTable.anon_step_token.is_(None)
                 | (PurchaseOrderTable.anon_step_token == step_token)),
            ).values(anon_step_token=step_token).returning(PurchaseOrderTable.id)).first() is not None

    @staticmethod
    def _anonymous_operation(conn, user_id, charge_id, step_token):
        if not step_token:
            return None
        return conn.execute(select(PaymentTable.id, PaymentTable.anon_operation_completed).join(
            PurchaseOrderTable, PurchaseOrderTable.payload == PaymentTable.payload,
        ).join(AnonAccessTable, AnonAccessTable.user_id == PaymentTable.user_id).where(
            PaymentTable.user_id == user_id, PaymentTable.charge_id == charge_id,
            PaymentTable.payment_type == "anon", PaymentTable.status == 1,
            PaymentTable.is_applied.is_(True), PaymentTable.is_refunded.is_(False),
            PurchaseOrderTable.user_id == user_id, PurchaseOrderTable.payment_type == "anon",
            PurchaseOrderTable.anon_step_token == step_token,
            AnonAccessTable.charge_id == charge_id, AnonAccessTable.revoked.is_(False),
        )).first()

    def anonymous_operation_status(self, user_id, charge_id, step_token, *, require_no_profile=False):
        """Return pending/completed only for this user's still-current paid grant."""
        with self.engine.begin() as conn:
            self._lock_account(conn, user_id)
            if require_no_profile and conn.scalar(select(UsersTable.id).where(UsersTable.user_id == user_id)) is not None:
                return None
            row = self._anonymous_operation(conn, user_id, charge_id, step_token)
            return ("completed" if row.anon_operation_completed else "pending") if row else None

    def apply_anonymous_profile(self, user_id, charge_id, step_token):
        """Apply one pending paid edit with refund exclusion and durable completion."""
        with self.engine.begin() as conn:
            self._lock_account(conn, user_id)
            row = self._anonymous_operation(conn, user_id, charge_id, step_token)
            if not row or row.anon_operation_completed:
                return False
            changed = conn.execute(update(UsersTable).where(
                UsersTable.user_id == user_id,
            ).values(is_anonymous=True).returning(UsersTable.id)).first()
            if not changed:
                return False
            conn.execute(update(PaymentTable).where(PaymentTable.id == row.id).values(anon_operation_completed=True))
            conn.execute(OutboxTable.__table__.insert().values(
                entity_type="user", entity_id=user_id, operation="index", status="pending", attempts=0,
            ))
        self._invalidate(user_id)
        return True

    def complete_anonymous_operation(self, user_id, charge_id, step_token):
        """Mark the FSM transition complete, only while its purchased grant is live."""
        with self.engine.begin() as conn:
            self._lock_account(conn, user_id)
            row = self._anonymous_operation(conn, user_id, charge_id, step_token)
            if not row or row.anon_operation_completed:
                return False
            conn.execute(update(PaymentTable).where(PaymentTable.id == row.id).values(anon_operation_completed=True))
            return True

    @staticmethod
    def _lock_account(conn, user_id):
        # The same advisory lock is used by profile persistence/deletion.
        conn.execute(text("SELECT pg_advisory_xact_lock(:user_id)"), {"user_id": user_id})
        user = conn.execute(select(UsersTable.expire_subscription_date, UsersTable.subscription_plan).where(
            UsersTable.user_id == user_id,
        ).with_for_update()).first()
        expiry = user.expire_subscription_date if user else None
        conn.execute(insert(BillingAccountTable).values(
            user_id=user_id, baseline_expires=expiry, expires_at=expiry,
            subscription_plan=user.subscription_plan if user else None,
        ).on_conflict_do_nothing(index_elements=["user_id"]))
        return conn.execute(select(BillingAccountTable.__table__).where(
            BillingAccountTable.user_id == user_id,
        ).with_for_update()).one()

    @staticmethod
    def sync_profile_entitlement(conn, user_id):
        """Call inside the profile creation transaction, holding the user lock."""
        account = conn.execute(select(BillingAccountTable.__table__).where(
            BillingAccountTable.user_id == user_id,
        )).first()
        if account:
            conn.execute(update(UsersTable).where(UsersTable.user_id == user_id).values(
                expire_subscription_date=account.expires_at or utc_now(),
                subscription_plan=account.subscription_plan,
            ))

    def _invalidate(self, user_id):
        invalidate = getattr(self, "invalidate_user", None)
        if invalidate:
            invalidate(user_id)

    def register_stars(self, *, user_id, charge_id, payment_type, payload, amount,
                       currency, plan_id, is_first_recurring=False):
        """Commit ledger and entitlement together; a failed grant rolls back both."""
        if currency != "XTR" or amount <= 0 or not charge_id:
            raise ValueError("invalid payment")
        if payment_type not in ("sub", "sub_auto", "anon"):
            raise ValueError("invalid payment type")
        days = 0 if payment_type == "anon" else plan_id
        if days not in (0, 3, 7, 30):
            raise ValueError("invalid plan")
        with self.engine.begin() as conn:
            account = self._lock_account(conn, user_id)
            order = conn.execute(select(PurchaseOrderTable.__table__).where(
                PurchaseOrderTable.payload == payload,
            )).first()
            if order and (order.user_id, order.payment_type, order.plan_id, order.amount, order.currency) != (
                user_id, payment_type, plan_id, amount, currency,
            ):
                raise ValueError("payment differs from order")
            now = utc_now()
            payment_id = conn.execute(insert(PaymentTable).values(
                invoice_id=uuid.uuid4().int % (2**63 - 1) or 1,
                user_id=user_id, payment_type=payment_type, payload=payload,
                amount=amount, currency=currency, plan_id=plan_id, status=1,
                is_applied=False, charge_id=charge_id, credited_days=days,
                applied_at=now,
            ).on_conflict_do_nothing(index_elements=["charge_id"]).returning(PaymentTable.id)).scalar_one_or_none()
            if payment_id is None:
                return False
            if payment_type == "anon":
                conn.execute(insert(AnonAccessTable).values(
                    user_id=user_id, charge_id=charge_id, paid_at=now, revoked=False,
                ).on_conflict_do_update(index_elements=["user_id"], set_={
                    "charge_id": charge_id, "paid_at": now, "revoked": False,
                }))
            else:
                expiry = max(account.expires_at or now, now) + timedelta(days=days)
                conn.execute(update(BillingAccountTable).where(BillingAccountTable.user_id == user_id).values(
                    expires_at=expiry, subscription_plan=plan_id,
                ))
                conn.execute(update(UsersTable).where(UsersTable.user_id == user_id).values(
                    expire_subscription_date=expiry, subscription_plan=plan_id,
                ))
            if payment_type == "sub_auto":
                active = conn.execute(select(AutoSubscriptionTable.id).where(
                    AutoSubscriptionTable.user_id == user_id,
                    AutoSubscriptionTable.payload == payload,
                )).first()
                if is_first_recurring or not active:
                    conn.execute(insert(AutoSubscriptionTable).values(
                        user_id=user_id, charge_id=charge_id, payload=payload, amount=amount, active=True,
                    ).on_conflict_do_nothing(index_elements=["charge_id"]))
            conn.execute(update(UsersTable).where(UsersTable.user_id == user_id).values(
                last_star_charge_id=charge_id, last_star_payment_type=payment_type,
            ))
            conn.execute(update(PaymentTable).where(PaymentTable.id == payment_id).values(is_applied=True))
            record(conn, "purchase", user_id, amount=amount, source=payment_type)
        self._invalidate(user_id)
        return True

    def active_subscription_ids(self, user_id, payload=None):
        """All active original recurring charge IDs, also after profile deletion."""
        with Session(self.engine) as session:
            query = select(AutoSubscriptionTable.charge_id).where(
                AutoSubscriptionTable.user_id == user_id, AutoSubscriptionTable.active.is_(True),
            )
            if payload is not None:
                query = query.where(AutoSubscriptionTable.payload == payload)
            return list(session.scalars(query.order_by(AutoSubscriptionTable.id)))

    def active_subscription_charge_ids(self, user_id):
        return self.active_subscription_ids(user_id)

    def mark_subscription_cancelled(self, user_id, charge_id):
        with self.engine.begin() as conn:
            conn.execute(update(AutoSubscriptionTable).where(
                AutoSubscriptionTable.user_id == user_id, AutoSubscriptionTable.charge_id == charge_id,
            ).values(active=False))

    def mark_refunded(self, id):
        with self.engine.begin() as conn:
            payment = conn.execute(select(PaymentTable.__table__).where(PaymentTable.id == id)).first()
            if not payment:
                return
            account = self._lock_account(conn, payment.user_id)
            changed = conn.execute(update(PaymentTable).where(
                PaymentTable.id == id, PaymentTable.is_refunded.is_(False), PaymentTable.status == 1,
            ).values(status=2, is_refunded=True).returning(PaymentTable.id)).first()
            if not changed:
                return
            if payment.payment_type == "anon":
                # A refund of an older purchase cannot revoke a later grant.
                revoked = conn.execute(update(AnonAccessTable).where(
                    AnonAccessTable.user_id == payment.user_id,
                    AnonAccessTable.charge_id == payment.charge_id,
                ).values(revoked=True).returning(AnonAccessTable.id)).first()
                if revoked:
                    conn.execute(update(UsersTable).where(UsersTable.user_id == payment.user_id).values(is_anonymous=False))
            elif payment.credited_days:
                # Replay paid durations, preserving every other purchase and elapsed time.
                expiry = account.baseline_expires
                plan = None
                rows = conn.execute(select(PaymentTable.__table__).where(
                    PaymentTable.user_id == payment.user_id, PaymentTable.is_applied.is_(True),
                    PaymentTable.is_refunded.is_(False), PaymentTable.credited_days > 0,
                ).order_by(PaymentTable.applied_at, PaymentTable.id))
                for row in rows:
                    expiry = max(expiry or row.applied_at, row.applied_at) + timedelta(days=row.credited_days)
                    plan = row.plan_id
                conn.execute(update(BillingAccountTable).where(BillingAccountTable.user_id == payment.user_id).values(
                    expires_at=expiry, subscription_plan=plan,
                ))
                self.sync_profile_entitlement(conn, payment.user_id)
            if payment.currency == "XTR":
                record(conn, "refund", payment.user_id, amount=payment.amount)
        self._invalidate(payment.user_id)

    def get_subscription_entitlement(self, user_id):
        """Return durable (expiry, plan) for restoring a recreated profile."""
        with self.engine.connect() as conn:
            row = conn.execute(select(BillingAccountTable.expires_at, BillingAccountTable.subscription_plan).where(
                BillingAccountTable.user_id == user_id,
            )).first()
            return (row.expires_at, row.subscription_plan) if row else (None, None)

    def latest_refundable(self, user_id):
        with Session(self.engine) as session:
            return session.scalar(select(PaymentTable).where(
                PaymentTable.user_id == user_id, PaymentTable.status == 1,
                PaymentTable.is_refunded.is_(False), PaymentTable.charge_id.is_not(None),
            ).order_by(PaymentTable.id.desc()).limit(1))
