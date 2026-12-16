# store/store.py
from contextlib import contextmanager

from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import Session

from store.models import BaseTable
from store.analytics import record
from store.repositories import (
    BotStartsRepository,
    BotForbiddenEventsRepository,
    DashboardStatsRepository,
    UsersRepository,
    AdminRepository,
    AdminActionsRepository,
    AnonAccessRepository,
    RateLimitsRepository,
    MediaRepository,
    ComplaintsRepository,
    SwipesRepository,
    MatchesRepository,
    ViewsRepository,
    OutboxRepository,
    BlockRepository,
    MetricsRepository,
    ConsentRepository,
    CityRepository,
    PaymentsRepository,
)
from config import DATABASE_URL


class Store:
    def __init__(self) -> None:
        self.db_url = DATABASE_URL
        self.engine = create_engine(
            self.db_url,
            echo=False,
            pool_pre_ping=True,
            pool_size=5,
            max_overflow=10,
            pool_timeout=30,
            pool_recycle=1800,
        )

        self.start = BotStartsRepository(self.engine)
        self.forbidden_event = BotForbiddenEventsRepository(self.engine)
        self.dashboard_stats = DashboardStatsRepository(self.engine)
        self.user = UsersRepository(self.engine)
        self.admin = AdminRepository(self.engine)
        self.admin_action = AdminActionsRepository(self.engine)
        self.anon_access = AnonAccessRepository(self.engine)
        self.rate_limit = RateLimitsRepository(self.engine)
        self.media = MediaRepository(self.engine)
        self.complaint = ComplaintsRepository(self.engine)
        self.swipe = SwipesRepository(self.engine)
        self.match = MatchesRepository(self.engine)
        self.view = ViewsRepository(self.engine)
        self.city = CityRepository(self.engine)
        self.payment = PaymentsRepository(self.engine)
        self.payment.invalidate_user = self.user._invalidate_user
        self.outbox = OutboxRepository(self.engine)
        self.block = BlockRepository(self.engine)
        self.metrics = MetricsRepository(self.engine)
        self.consent = ConsentRepository(self.engine)

    def init_db(self) -> None:
        BaseTable.metadata.create_all(self.engine)
        with self.engine.begin() as conn:
            conn.execute(text('ALTER TABLE "Cities" ADD COLUMN IF NOT EXISTS country TEXT'))
            conn.execute(text('ALTER TABLE "Cities" ADD COLUMN IF NOT EXISTS region TEXT'))
            conn.execute(text('ALTER TABLE "Users" ADD COLUMN IF NOT EXISTS city_id INTEGER REFERENCES "Cities"(id)'))
            conn.execute(text('ALTER TABLE "ReportSubscriptions" ADD COLUMN IF NOT EXISTS retry_at TIMESTAMP'))
            record(conn, "collection_started", key="v1")
            conn.execute(text('ALTER TABLE "BotStarts" ADD COLUMN IF NOT EXISTS username TEXT'))
        self._ensure_column(
            "moderation_status",
            "TEXT NOT NULL DEFAULT 'pending'",
        )
        self._ensure_column("subscription_plan", "INTEGER")
        self._ensure_impression_columns()
        self._ensure_version_columns()
        self._ensure_find_sex_column()
        self._ensure_payment_columns()
        self._ensure_billing_schema()
        self._ensure_match_columns()
        self._ensure_complaint_columns()
        self._ensure_unique_indexes()
        self.outbox.reset_stale()
        self.complaint.reset_stale_ai()
        self._sync_sequences()

        with self.engine.begin() as conn:
            conn.execute(
                text(
                    """
                    UPDATE "Users"
                    SET is_approved = TRUE, moderation_status = 'approved'
                    WHERE moderation_status IS NULL
                       OR moderation_status = ''
                       OR moderation_status = 'pending'
                    """
                )
            )

    def _ensure_column(self, name: str, definition: str) -> None:
        columns = {column["name"] for column in inspect(self.engine).get_columns("Users")}
        if name not in columns:
            with self.engine.begin() as conn:
                conn.execute(
                    text(f'ALTER TABLE "Users" ADD COLUMN {name} {definition}')
                )

    def _ensure_complaint_columns(self) -> None:
        with self.engine.begin() as conn:
            conn.execute(
                text('ALTER TABLE "Complaints" ADD COLUMN IF NOT EXISTS claimed_at TIMESTAMP')
            )
            conn.execute(
                text(
                    'ALTER TABLE "Complaints" ADD COLUMN IF NOT EXISTS ai_status '
                    "TEXT NOT NULL DEFAULT 'none'"
                )
            )
            conn.execute(
                text('ALTER TABLE "Complaints" ADD COLUMN IF NOT EXISTS ai_verdict TEXT')
            )
            conn.execute(
                text('ALTER TABLE "Complaints" ADD COLUMN IF NOT EXISTS ai_reason TEXT')
            )
            conn.execute(
                text(
                    'ALTER TABLE "Complaints" ADD COLUMN IF NOT EXISTS ai_attempts '
                    "INTEGER NOT NULL DEFAULT 0"
                )
            )
            conn.execute(
                text('ALTER TABLE "Complaints" ADD COLUMN IF NOT EXISTS ai_error TEXT')
            )
            conn.execute(
                text('ALTER TABLE "Complaints" ADD COLUMN IF NOT EXISTS ai_reviewed_at TIMESTAMP')
            )
            conn.execute(
                text('ALTER TABLE "Complaints" ADD COLUMN IF NOT EXISTS ai_input TEXT')
            )

    def _ensure_match_columns(self) -> None:
        with self.engine.begin() as conn:
            conn.execute(
                text(
                    'ALTER TABLE "Matches" ADD COLUMN IF NOT EXISTS contact_sent '
                    "BOOLEAN DEFAULT FALSE NOT NULL"
                )
            )

    def _ensure_find_sex_column(self) -> None:
        with self.engine.begin() as conn:
            conn.execute(text('ALTER TABLE "Users" ADD COLUMN IF NOT EXISTS find_sex TEXT'))
            conn.execute(
                text(
                    "UPDATE \"Users\" SET find_sex = "
                    "CASE WHEN sex THEN 'female' ELSE 'male' END "
                    "WHERE find_sex IS NULL"
                )
            )

    def _ensure_payment_columns(self) -> None:
        with self.engine.begin() as conn:
            conn.execute(text('ALTER TABLE "Payments" ADD COLUMN IF NOT EXISTS charge_id TEXT'))
            conn.execute(
                text(
                    'ALTER TABLE "Payments" ADD COLUMN IF NOT EXISTS currency TEXT '
                    "DEFAULT 'XTR' NOT NULL"
                )
            )
            conn.execute(text('ALTER TABLE "Payments" ADD COLUMN IF NOT EXISTS plan_id INTEGER'))
            conn.execute(
                text(
                    'ALTER TABLE "Payments" ADD COLUMN IF NOT EXISTS is_refunded BOOLEAN '
                    "DEFAULT FALSE NOT NULL"
                )
            )
            conn.execute(
                text(
                    "DO $$ BEGIN "
                    "IF NOT EXISTS (SELECT 1 FROM pg_constraint "
                    "WHERE conname = 'uq_payments_charge_id') THEN "
                    'ALTER TABLE "Payments" ADD CONSTRAINT uq_payments_charge_id '
                    "UNIQUE (charge_id); "
                    "END IF; "
                    "END $$;"
                )
            )

    def _ensure_billing_schema(self) -> None:
        """Idempotent migration: preserve legacy access and every financial record."""
        with self.engine.begin() as conn:
            conn.execute(text('ALTER TABLE "Payments" ADD COLUMN IF NOT EXISTS credited_days INTEGER NOT NULL DEFAULT 0'))
            conn.execute(text('ALTER TABLE "Payments" ADD COLUMN IF NOT EXISTS applied_at TIMESTAMP'))
            conn.execute(text('ALTER TABLE "Payments" ADD COLUMN IF NOT EXISTS anon_operation_completed BOOLEAN NOT NULL DEFAULT FALSE'))
            conn.execute(text('ALTER TABLE "PurchaseOrders" ADD COLUMN IF NOT EXISTS anon_step_token TEXT'))
            # Resolve actual FK names rather than assuming PostgreSQL's default name.
            for fk in inspect(conn).get_foreign_keys("Payments"):
                if fk["referred_table"] == "Users" and "user_id" in fk["constrained_columns"]:
                    name = conn.dialect.identifier_preparer.quote(fk["name"])
                    conn.execute(text(f'ALTER TABLE "Payments" DROP CONSTRAINT {name}'))
            conn.execute(text('ALTER TABLE "Outbox" ADD COLUMN IF NOT EXISTS lease_until TIMESTAMP'))
            conn.execute(text('ALTER TABLE "Outbox" ADD COLUMN IF NOT EXISTS retry_at TIMESTAMP'))
            conn.execute(text('ALTER TABLE "Outbox" ADD COLUMN IF NOT EXISTS lease_token TEXT'))
            conn.execute(text('''INSERT INTO "BillingAccounts" (user_id, baseline_expires, expires_at, subscription_plan)
                SELECT user_id, expire_subscription_date, expire_subscription_date, subscription_plan FROM "Users"
                ON CONFLICT (user_id) DO NOTHING'''))
            # An old anon/one-off purchase may have overwritten Users.last_star_*.
            conn.execute(text('''INSERT INTO "AutoSubscriptions" (user_id, charge_id, payload, amount, active)
                SELECT DISTINCT ON (user_id, payload) user_id, charge_id, COALESCE(payload, ''), amount, TRUE
                FROM "Payments" WHERE payment_type = 'sub_auto' AND status = 1
                    AND is_refunded = FALSE AND charge_id IS NOT NULL
                    AND NOT EXISTS (SELECT 1 FROM "AutoSubscriptions" a
                        WHERE a.user_id = "Payments".user_id AND a.payload = COALESCE("Payments".payload, ''))
                ORDER BY user_id, payload, id
                ON CONFLICT (charge_id) DO NOTHING'''))
            conn.execute(text('''INSERT INTO "AutoSubscriptions" (user_id, charge_id, payload, amount, active)
                SELECT user_id, last_star_charge_id, 'legacy:' || user_id::text, 0, TRUE FROM "Users"
                WHERE last_star_payment_type = 'sub_auto' AND last_star_charge_id IS NOT NULL
                    AND NOT EXISTS (SELECT 1 FROM "AutoSubscriptions" a WHERE a.user_id = "Users".user_id)
                ON CONFLICT (charge_id) DO NOTHING'''))
            conn.execute(text('''INSERT INTO "PurchaseOrders" (payload, user_id, payment_type, plan_id, amount, currency)
                SELECT DISTINCT ON (payload) payload, user_id, payment_type, COALESCE(plan_id, 30), amount, currency
                FROM "Payments" WHERE payment_type = 'sub_auto' AND payload IS NOT NULL AND payload <> ''
                ORDER BY payload, id ON CONFLICT (payload) DO NOTHING'''))

    def _ensure_impression_columns(self) -> None:
        with self.engine.begin() as conn:
            conn.execute(text('ALTER TABLE "Views" ADD COLUMN IF NOT EXISTS impression_id TEXT'))
            conn.execute(
                text(
                    """
                    UPDATE "Views" SET impression_id =
                        md5(random()::text || id::text || clock_timestamp()::text)
                    WHERE impression_id IS NULL
                    """
                )
            )
            conn.execute(text('ALTER TABLE "Views" ALTER COLUMN impression_id SET NOT NULL'))
            conn.execute(
                text('ALTER TABLE "Swipes" ADD COLUMN IF NOT EXISTS impression_id TEXT')
            )

    def _ensure_version_columns(self) -> None:
        with self.engine.begin() as conn:
            conn.execute(
                text(
                    """
                    ALTER TABLE "Users" ADD COLUMN IF NOT EXISTS consent_version
                    INTEGER NOT NULL DEFAULT 1
                    """
                )
            )
            conn.execute(
                text('ALTER TABLE "Swipes" ADD COLUMN IF NOT EXISTS target_consent_version INTEGER')
            )
            conn.execute(text('ALTER TABLE "Views" ADD COLUMN IF NOT EXISTS target_consent_version INTEGER'))
            # Old impressions have no snapshot. Preserve their cooldown until the next edit.
            conn.execute(text('''UPDATE "Views" v SET target_consent_version = u.consent_version
                FROM "Users" u WHERE v.target_user_id = u.user_id AND v.target_consent_version IS NULL
                  AND v.created_at > (now() AT TIME ZONE 'UTC') - interval '7 days' '''))
            conn.execute(
                text('ALTER TABLE "Users" ADD COLUMN IF NOT EXISTS last_star_charge_id TEXT')
            )
            conn.execute(
                text('ALTER TABLE "Users" ADD COLUMN IF NOT EXISTS last_star_payment_type TEXT')
            )
            conn.execute(
                text(
                    """
                    UPDATE "Swipes" SET target_consent_version =
                        COALESCE((SELECT consent_version FROM "Users" WHERE "Users".user_id = "Swipes".target_user_id), 1)
                    WHERE target_consent_version IS NULL
                    """
                )
            )
            conn.execute(
                text(
                    """
                    ALTER TABLE "Matches" ADD COLUMN IF NOT EXISTS is_active
                    BOOLEAN NOT NULL DEFAULT TRUE
                    """
                )
            )
            conn.execute(
                text(
                    """
                    ALTER TABLE "Matches" ADD COLUMN IF NOT EXISTS first_revealed
                    BOOLEAN NOT NULL DEFAULT FALSE
                    """
                )
            )
            conn.execute(
                text(
                    """
                    ALTER TABLE "Matches" ADD COLUMN IF NOT EXISTS second_revealed
                    BOOLEAN NOT NULL DEFAULT FALSE
                    """
                )
            )

    def _ensure_unique_indexes(self) -> None:
        with self.engine.begin() as conn:
            # Удаляем возможные дубли до создания уникального индекса
            conn.execute(
                text(
                    """
                    DELETE FROM "Swipes" WHERE id NOT IN (
                        SELECT MIN(id) FROM "Swipes"
                        GROUP BY user_id, target_user_id, target_version
                    )
                    """
                )
            )
            conn.execute(
                text(
                    """
                    CREATE UNIQUE INDEX IF NOT EXISTS uq_swipe_user_target_version
                    ON "Swipes" (user_id, target_user_id, target_version)
                    """
                )
            )
            conn.execute(
                text(
                    """
                    CREATE UNIQUE INDEX IF NOT EXISTS uq_match_pair
                    ON "Matches" (first_user_id, second_user_id)
                    """
                )
            )
            conn.execute(
                text(
                    """
                    CREATE UNIQUE INDEX IF NOT EXISTS uq_view_impression
                    ON "Views" (impression_id)
                    """
                )
            )
            conn.execute(
                text(
                    """
                    CREATE UNIQUE INDEX IF NOT EXISTS uq_swipe_impression
                    ON "Swipes" (impression_id)
                    """
                )
            )
            for index_name, table_name, columns in (
                ("ix_users_created_at", "Users", "created_at"),
                ("ix_botstarts_created_at", "BotStarts", "created_at"),
                ("ix_botforbidden_created_at", "BotForbiddenEvents", "created_at"),
                ("ix_views_user_created", "Views", "user_id, created_at"),
                ("ix_views_pair_time", "Views", "user_id, target_user_id, created_at"),
                ("ix_users_search", "Users", "sex, age"),
                ("ix_swipes_target", "Swipes", "target_user_id"),
                ("ix_users_moderation", "Users", "moderation_status"),
                ("ix_matches_first", "Matches", "first_user_id"),
                ("ix_matches_second", "Matches", "second_user_id"),
            ):
                conn.execute(
                    text(
                        f'CREATE INDEX IF NOT EXISTS {index_name} '
                        f'ON "{table_name}" ({columns})'
                    )
                )

    def _sync_sequences(self) -> None:
        """После переноса данных с явными id счётчики PostgreSQL могли отстать."""
        with self.engine.begin() as conn:
            for table in BaseTable.metadata.sorted_tables:
                pk = list(table.primary_key.columns)
                if len(pk) != 1 or pk[0].name != "id":
                    continue
                seq = conn.execute(
                    text(f'SELECT pg_get_serial_sequence(\'"{table.name}"\', \'id\')')
                ).scalar()
                if not seq:
                    continue
                conn.execute(
                    text(
                        f"SELECT setval('{seq}'::regclass, "
                        f"GREATEST(COALESCE((SELECT MAX(id) FROM \"{table.name}\"), 0), 1), "
                        f"(SELECT COUNT(*) FROM \"{table.name}\") > 0)"
                    )
                )

    def drop_all(self) -> None:
        BaseTable.metadata.drop_all(self.engine)

    @contextmanager
    def session_scope(self):
        with Session(self.engine) as session:
            try:
                yield session
                session.commit()
            except Exception:
                session.rollback()
                raise
