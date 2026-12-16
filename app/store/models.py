from datetime import date, datetime

from sqlalchemy import (
    BigInteger,
    Date,
    Integer,
    Float,
    TIMESTAMP,
    text as sql_text,
    Boolean,
    Text,
    ForeignKey,
    UniqueConstraint,
    Index,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

class BaseTable(DeclarativeBase):
    # так как уже DeclarativeBase строчка излишняя
    # __abstract__ = True
    
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    created_at: Mapped[datetime] = mapped_column(TIMESTAMP, server_default=sql_text("CURRENT_TIMESTAMP"))
    
class AnalyticsEvent(BaseTable):
    __tablename__ = "AnalyticsEvents"
    __table_args__ = (
        Index("ix_event_kind_time", "kind", "created_at"),
        Index("ix_event_user_time", "user_id", "created_at"),
        Index("ix_event_peer", "peer_id"),
        Index("ix_event_time", "created_at"),
    )
    kind: Mapped[str] = mapped_column(Text)
    user_id: Mapped[int | None] = mapped_column(BigInteger)
    peer_id: Mapped[int | None] = mapped_column(BigInteger)
    event_key: Mapped[str | None] = mapped_column(Text, unique=True)
    amount: Mapped[int] = mapped_column(Integer, default=0)
    source: Mapped[str | None] = mapped_column(Text)


class DailyActivity(BaseTable):
    __tablename__ = "UserDailyActivity"
    __table_args__ = (
        UniqueConstraint("user_id", "day", name="uq_activity_user_day"),
        Index("ix_activity_day", "day"),
        Index("ix_activity_last", "last_activity"),
    )
    user_id: Mapped[int] = mapped_column(BigInteger)
    day: Mapped[date] = mapped_column(Date)
    last_activity: Mapped[datetime] = mapped_column(TIMESTAMP)


class ReportSubscription(BaseTable):
    __tablename__ = "ReportSubscriptions"
    user_id: Mapped[int] = mapped_column(BigInteger, unique=True)
    last_report: Mapped[date | None] = mapped_column(Date)
    retry_at: Mapped[datetime | None] = mapped_column(TIMESTAMP)


class BotStartTable(BaseTable):
    """One row per user who pressed /start for the first time."""
    __tablename__ = "BotStarts"
    __table_args__ = (
        UniqueConstraint("user_id", name="uq_botstarts_user_id"),
        Index("ix_botstarts_created_at", "created_at"),
    )
    user_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    username: Mapped[str | None] = mapped_column(Text, nullable=True)


class BotForbiddenEventTable(BaseTable):
    """One anonymous row per Telegram Forbidden response detected by the bot."""

    __tablename__ = "BotForbiddenEvents"
    __table_args__ = (Index("ix_botforbidden_created_at", "created_at"),)


class UsersTable(BaseTable):
    __tablename__ = "Users"
    __table_args__ = (Index("ix_users_created_at", "created_at"),)

    # телеграм id
    user_id: Mapped[int] = mapped_column(BigInteger, nullable=False, unique=True)
    # имя
    name: Mapped[str] = mapped_column(Text)
    # возраст
    age: Mapped[int] = mapped_column(Integer)
    # город
    city: Mapped[str] = mapped_column(Text)
    city_id: Mapped[int | None] = mapped_column(Integer, ForeignKey("Cities.id"))
    # пол
    sex: Mapped[bool] = mapped_column(Boolean)
    # кто интересен: male / female / any
    find_sex: Mapped[str | None] = mapped_column(Text, nullable=True)
    # текст анкеты
    text: Mapped[str] = mapped_column(Text)
    # прошла модерацию
    is_approved: Mapped[bool] = mapped_column(Boolean, default=False)
    moderation_status: Mapped[str] = mapped_column(Text, nullable=False, default="pending", server_default=sql_text("'pending'"))
    # версия анкеты (для сброса лайков/дизлайков при изменениях)
    profile_version: Mapped[int] = mapped_column(Integer, default=1)
    # когда закончиться подписка
    expire_subscription_date: Mapped[datetime] = mapped_column(TIMESTAMP, default=None)
    subscription_plan: Mapped[int | None] = mapped_column(Integer, nullable=True, default=None)
    # растёт только при существенных изменениях, влияющих на решение о знакомстве
    consent_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default=sql_text("1"))
    last_star_charge_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    last_star_payment_type: Mapped[str | None] = mapped_column(Text, nullable=True)
    # анкета включена/выключена
    is_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    # анонимно?
    is_anonymous: Mapped[bool] = mapped_column(Boolean, default=False)
    
    
class AdminTable(BaseTable):
    __tablename__ = "Admins"

    # телеграм id
    user_id: Mapped[int] = mapped_column(BigInteger, nullable=False, unique=True)
    # уровень привелегий
    level: Mapped[int] = mapped_column(Integer, default=0)
    
class MediaTable(BaseTable):
    __tablename__ = "Media"

    # путь к медиа
    path: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    # id пользователя
    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("Users.user_id"), nullable=False)
    # версия анкеты (для сброса лайков/дизлайков при изменениях)
    profile_version: Mapped[int] = mapped_column(Integer, default=1)


class CityTable(BaseTable):
    __tablename__ = "Cities"

    name: Mapped[str] = mapped_column(Text, nullable=False)
    norm: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    country: Mapped[str | None] = mapped_column(Text)
    region: Mapped[str | None] = mapped_column(Text)
    lat: Mapped[float] = mapped_column(Float, nullable=False)
    lon: Mapped[float] = mapped_column(Float, nullable=False)


class AnonAccessTable(BaseTable):
    __tablename__ = "AnonAccess"

    user_id: Mapped[int] = mapped_column(BigInteger, nullable=False, unique=True)
    paid_at: Mapped[datetime] = mapped_column(
        TIMESTAMP, nullable=False, server_default=sql_text("CURRENT_TIMESTAMP")
    )
    charge_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    revoked: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=sql_text("FALSE")
    )


class RateLimitTable(BaseTable):
    __tablename__ = "RateLimits"
    __table_args__ = (
        UniqueConstraint("user_id", "bucket", name="uq_rate_user_bucket"),
    )

    user_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    bucket: Mapped[int] = mapped_column(BigInteger, nullable=False)
    count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_seen_at: Mapped[datetime] = mapped_column(
        TIMESTAMP, nullable=False, server_default=sql_text("CURRENT_TIMESTAMP")
    )


class AdminActionTable(BaseTable):
    __tablename__ = "AdminActions"

    actor_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    action: Mapped[str] = mapped_column(Text, nullable=False)
    target_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    details: Mapped[str | None] = mapped_column(Text, nullable=True)


class ComplaintTable(BaseTable):
    __tablename__ = "Complaints"

    # id пользователя
    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("Users.user_id"), nullable=False)
    # id пользователя, кого жалуют
    target_user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("Users.user_id"), nullable=True)
    # id сообщения пользователя
    user_message_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    # 0 - жалоба на сервис, 1 - жалоба на анкету
    complaint_type: Mapped[int] = mapped_column(Integer, default=0)
    # id администратора
    admin_id: Mapped[int] = mapped_column(BigInteger, nullable=True)
    # id пересланного сообщения администратору
    admin_message_id: Mapped[int] = mapped_column(BigInteger, nullable=True)
    # 0 - новое, 1 - в работе, 2 - отвечено
    status: Mapped[int] = mapped_column(Integer, default=0)
    claimed_at: Mapped[datetime | None] = mapped_column(TIMESTAMP, nullable=True)

    # Автоматическая проверка жалобы через DeepSeek (браузер на сервере)
    # none - не требуется, pending - в очереди, processing/done/failed
    ai_status: Mapped[str] = mapped_column(
        Text, nullable=False, default="none", server_default=sql_text("'none'")
    )
    ai_verdict: Mapped[str | None] = mapped_column(Text, nullable=True)
    ai_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    ai_attempts: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=sql_text("0")
    )
    ai_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    ai_input: Mapped[str | None] = mapped_column(Text, nullable=True)
    ai_reviewed_at: Mapped[datetime | None] = mapped_column(TIMESTAMP, nullable=True)


class SwipeTable(BaseTable):
    __tablename__ = "Swipes"
    __table_args__ = (
        UniqueConstraint(
            "user_id", "target_user_id", "target_version",
            name="uq_swipe_user_target_version",
        ),
    )

    # кто смотрел
    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("Users.user_id"), nullable=False)
    # чью анкету смотрел
    target_user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("Users.user_id"), nullable=False)
    # версия анкеты на момент просмотра
    target_version: Mapped[int] = mapped_column(Integer, nullable=False)
    # 1 - лайк, 0 - дизлайк
    action: Mapped[int] = mapped_column(Integer, nullable=False)
    # конкретный показ анкеты, к которому относится действие
    impression_id: Mapped[str | None] = mapped_column(Text, nullable=True, unique=True)
    # версия согласия цели на момент свайпа
    target_consent_version: Mapped[int | None] = mapped_column(Integer, nullable=True)


class MatchTable(BaseTable):
    __tablename__ = "Matches"
    __table_args__ = (
        UniqueConstraint(
            "first_user_id", "second_user_id",
            name="uq_match_pair",
        ),
    )

    # Каноническая пара: first_user_id < second_user_id
    first_user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("Users.user_id"), nullable=False)
    second_user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("Users.user_id"), nullable=False)
    first_version: Mapped[int] = mapped_column(Integer, nullable=False)
    second_version: Mapped[int] = mapped_column(Integer, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default=sql_text("TRUE"))
    first_revealed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=sql_text("FALSE"))
    second_revealed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=sql_text("FALSE"))
    contact_sent: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=sql_text("FALSE"))

class BlockTable(BaseTable):
    __tablename__ = "Blocks"
    __table_args__ = (
        UniqueConstraint("user_id", "blocked_user_id", name="uq_block_pair"),
    )

    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("Users.user_id"), nullable=False)
    blocked_user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("Users.user_id"), nullable=False)


class PersistentBlockTable(BaseTable):
    """Блокировки по Telegram ID, не зависящие от существования анкеты."""

    __tablename__ = "PersistentBlocks"
    __table_args__ = (
        UniqueConstraint("user_id", "blocked_user_id", name="uq_persistent_block_pair"),
    )

    user_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    blocked_user_id: Mapped[int] = mapped_column(BigInteger, nullable=False)


class FsmStateTable(BaseTable):
    __tablename__ = "FsmStates"

    storage_key: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    state: Mapped[str | None] = mapped_column(Text, nullable=True)
    data_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")


class MetricTable(BaseTable):
    __tablename__ = "Metrics"
    __table_args__ = (
        UniqueConstraint("name", name="uq_metric_name"),
    )

    name: Mapped[str] = mapped_column(Text, nullable=False)
    value: Mapped[int] = mapped_column(Integer, nullable=False, default=0)


class ConsentTable(BaseTable):
    __tablename__ = "Consents"
    __table_args__ = (
        UniqueConstraint("user_id", "document", name="uq_consent_user_doc"),
    )

    user_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    document: Mapped[str] = mapped_column(Text, nullable=False)
    accepted_at: Mapped[datetime] = mapped_column(
        TIMESTAMP, nullable=False, server_default=sql_text("CURRENT_TIMESTAMP")
    )


class OutboxTable(BaseTable):
    __tablename__ = "Outbox"

    entity_type: Mapped[str] = mapped_column(Text, nullable=False, default="user")
    entity_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    operation: Mapped[str] = mapped_column(Text, nullable=False)  # index / delete
    status: Mapped[str] = mapped_column(Text, nullable=False, default="pending")
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    lease_until: Mapped[datetime | None] = mapped_column(TIMESTAMP)
    retry_at: Mapped[datetime | None] = mapped_column(TIMESTAMP)
    lease_token: Mapped[str | None] = mapped_column(Text)


class ViewTable(BaseTable):
    __tablename__ = "Views"
    __table_args__ = (
        UniqueConstraint("impression_id", name="uq_view_impression"),
    )

    # кто посмотрел анкету
    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("Users.user_id"), nullable=False)
    # чью анкету посмотрел
    target_user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("Users.user_id"), nullable=False)
    # идентификатор конкретного показа
    impression_id: Mapped[str] = mapped_column(Text, nullable=False)
    target_consent_version: Mapped[int | None] = mapped_column(Integer)


class PaymentTable(BaseTable):
    __tablename__ = "Payments"
    __table_args__ = (
        UniqueConstraint("charge_id", name="uq_payments_charge_id"),
    )

    invoice_id: Mapped[int] = mapped_column(BigInteger, nullable=False, unique=True)
    # Financial records outlive profile deletion and also exist before registration.
    user_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    payment_type: Mapped[str] = mapped_column(Text, nullable=False)
    payload: Mapped[str] = mapped_column(Text, nullable=True, default="")
    amount: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[int] = mapped_column(Integer, nullable=False, default=0)  # 0 pending, 1 paid
    is_applied: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    charge_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    currency: Mapped[str] = mapped_column(
        Text, nullable=False, default="XTR", server_default=sql_text("'XTR'")
    )
    plan_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    is_refunded: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=sql_text("FALSE")
    )
    credited_days: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    applied_at: Mapped[datetime | None] = mapped_column(TIMESTAMP)
    anon_operation_completed: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=sql_text("FALSE")
    )


class BillingAccountTable(BaseTable):
    __tablename__ = "BillingAccounts"
    user_id: Mapped[int] = mapped_column(BigInteger, nullable=False, unique=True)
    baseline_expires: Mapped[datetime | None] = mapped_column(TIMESTAMP)
    expires_at: Mapped[datetime | None] = mapped_column(TIMESTAMP)
    subscription_plan: Mapped[int | None] = mapped_column(Integer)


class PurchaseOrderTable(BaseTable):
    __tablename__ = "PurchaseOrders"
    payload: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    user_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    payment_type: Mapped[str] = mapped_column(Text, nullable=False)
    plan_id: Mapped[int | None] = mapped_column(Integer)
    amount: Mapped[int] = mapped_column(Integer, nullable=False)
    currency: Mapped[str] = mapped_column(Text, nullable=False, default="XTR")
    anon_step_token: Mapped[str | None] = mapped_column(Text)


class AutoSubscriptionTable(BaseTable):
    __tablename__ = "AutoSubscriptions"
    user_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    charge_id: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    payload: Mapped[str] = mapped_column(Text, nullable=False)
    amount: Mapped[int] = mapped_column(Integer, nullable=False)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default=sql_text("TRUE"))
