# store/repositories.py
import threading
import time
import uuid
from collections import OrderedDict
from functools import wraps
from secrets import token_urlsafe
from typing import Type, TypeVar, Generic, Optional, List, Dict, Any
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from sqlalchemy import and_, cast, func, or_, select, text, String
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session, aliased
from sqlalchemy.engine import Engine

from utilits.dt import utc_now
from store.analytics import forget, record, touch
from store.payment_logic import PaymentOperations

from store.models import (
    AdminActionTable,
    AnonAccessTable,
    RateLimitTable,
    BaseTable,
    BotStartTable,
    BotForbiddenEventTable,
    ConsentTable,
    UsersTable,
    AdminTable,
    MediaTable,
    ComplaintTable,
    SwipeTable,
    MatchTable,
    ViewTable,
    OutboxTable,
    BlockTable,
    MetricTable,
    PersistentBlockTable,
    CityTable,
    PaymentTable,
)

ModelT = TypeVar("ModelT", bound=BaseTable)


class Repository(Generic[ModelT]):
    def __init__(self, engine: Engine, model: Type[ModelT]):
        self.engine = engine
        self.model = model

    # --- базовые CRUD ---
    def create(self, **fields) -> int:
        with Session(self.engine) as session:
            obj = self.model(**fields)  # type: ignore[arg-type]
            session.add(obj)
            session.commit()
            session.refresh(obj)
            return obj.id

    def get(self, id: int) -> Optional[ModelT]:
        with Session(self.engine) as session:
            return session.get(self.model, id)

    def list(
        self,
        *,
        limit: int = 100,
        offset: int = 0,
        order_by: Optional[Any] = None,
        **filters: Any,
    ) -> List[ModelT]:
        with Session(self.engine) as session:
            query = session.query(self.model)

            for field_name, value in filters.items():
                if value is None:
                    continue
                query = query.filter(getattr(self.model, field_name) == value)

            if order_by is None:
                order_by = self.model.id  # type: ignore[attr-defined]

            query = query.order_by(order_by)
            return query.offset(offset).limit(limit).all()

    def count(self, **filters: Any) -> int:
        with Session(self.engine) as session:
            query = session.query(func.count(self.model.id))

            for field_name, value in filters.items():
                if value is None:
                    continue
                query = query.filter(getattr(self.model, field_name) == value)

            return int(query.scalar() or 0)

    def update(self, id: int, **fields) -> bool:
        with Session(self.engine) as session:
            obj = session.get(self.model, id)
            if not obj:
                return False

            for field_name, value in fields.items():
                setattr(obj, field_name, value)

            session.commit()
            return True

    def delete(self, id: int) -> bool:
        with Session(self.engine) as s:
            obj = s.get(self.model, id)
            if not obj:
                return False
            s.delete(obj)
            s.commit()
            return True


class BotStartsRepository(Repository[BotStartTable]):
    """Atomically register the first /start from a Telegram user."""

    def __init__(self, engine: Engine):
        super().__init__(engine, BotStartTable)

    def mark_first(self, user_id: int, username: str | None = None, source=None) -> bool:
        """Insert the unique user row and increment the metric in one transaction."""
        stmt = (
            pg_insert(BotStartTable)
            .values(user_id=user_id, username=username)
            .on_conflict_do_nothing(index_elements=["user_id"])
            .returning(BotStartTable.id)
        )
        with self.engine.begin() as conn:
            inserted_id = conn.execute(stmt).scalar_one_or_none()
            if inserted_id is None:
                return False

            record(conn, "start", user_id, source=source)
            conn.execute(
                pg_insert(MetricTable)
                .values(name="bot_starts", value=1)
                .on_conflict_do_update(
                    index_elements=["name"],
                    set_={"value": MetricTable.value + 1},
                )
            )
            return True

    def get_participant(self, user_id: int):
        with Session(self.engine) as session:
            return session.query(BotStartTable, UsersTable).outerjoin(
                UsersTable, UsersTable.user_id == BotStartTable.user_id
            ).filter(BotStartTable.user_id == user_id).first()

    def record_activity(self, user_id: int, username: str | None) -> None:
        with Session(self.engine) as session:
            touch(session, user_id, utc_now())
            session.query(BotStartTable).filter(
                BotStartTable.user_id == user_id, BotStartTable.username.is_distinct_from(username)
            ).update(
                {BotStartTable.username: username}, synchronize_session=False
            )
            session.commit()

    def list_participants(self, *, status: str = "all", search: str | None = None,
                          limit: int = 10, offset: int = 0):
        with Session(self.engine) as session:
            query = session.query(BotStartTable, UsersTable).outerjoin(
                UsersTable, UsersTable.user_id == BotStartTable.user_id
            )
            if status == "profile":
                query = query.filter(UsersTable.user_id.is_not(None))
            elif status == "no_profile":
                query = query.filter(UsersTable.user_id.is_(None))
            if search:
                pattern = f"%{search.strip()}%"
                query = query.filter(or_(
                    cast(BotStartTable.user_id, String).ilike(pattern),
                    BotStartTable.username.ilike(pattern),
                ))
            return query.order_by(BotStartTable.created_at.desc()).offset(offset).limit(limit).all()

    def count_participants(self, *, status: str = "all", search: str | None = None) -> int:
        with Session(self.engine) as session:
            query = session.query(func.count(BotStartTable.id)).outerjoin(
                UsersTable, UsersTable.user_id == BotStartTable.user_id
            )
            if status == "profile":
                query = query.filter(UsersTable.user_id.is_not(None))
            elif status == "no_profile":
                query = query.filter(UsersTable.user_id.is_(None))
            if search:
                pattern = f"%{search.strip()}%"
                query = query.filter(or_(
                    cast(BotStartTable.user_id, String).ilike(pattern),
                    BotStartTable.username.ilike(pattern),
                ))
            return int(query.scalar() or 0)


class BotForbiddenEventsRepository(Repository[BotForbiddenEventTable]):
    """Anonymous event log for detected Telegram 403 responses."""

    def __init__(self, engine: Engine):
        super().__init__(engine, BotForbiddenEventTable)

    def record(self) -> None:
        """Persist the event and lifetime counter atomically."""
        stmt = pg_insert(MetricTable).values(name="bot_blocked", value=1)
        stmt = stmt.on_conflict_do_update(
            index_elements=["name"],
            set_={"value": MetricTable.value + 1},
        )
        with self.engine.begin() as conn:
            conn.execute(
                pg_insert(BotForbiddenEventTable).values(created_at=utc_now())
            )
            conn.execute(stmt)


class DashboardStatsRepository:
    """Aggregated, timezone-aware data for the Telegram HTML statistics widget."""

    TIMEZONE = ZoneInfo("Europe/Kyiv")
    PERIODS = {"24h", "7d", "30d", "all"}

    def __init__(self, engine: Engine):
        self.engine = engine

    @staticmethod
    def _month_start(value: datetime) -> datetime:
        return value.replace(day=1, hour=0, minute=0, second=0, microsecond=0)

    @staticmethod
    def _previous_month(value: datetime) -> datetime:
        year = value.year
        month = value.month - 1
        if month == 0:
            year -= 1
            month = 12
        return value.replace(
            year=year, month=month, day=1,
            hour=0, minute=0, second=0, microsecond=0,
        )

    def get_widget_stats(self, period: str) -> Dict[str, Any]:
        if period not in self.PERIODS:
            raise ValueError("Unsupported statistics period")

        now_local = datetime.now(self.TIMEZONE)
        if period == "24h":
            grain = "hour"
            last_bucket = now_local.replace(minute=0, second=0, microsecond=0)
            buckets = [
                last_bucket - timedelta(hours=offset)
                for offset in reversed(range(24))
            ]
        elif period == "7d":
            grain = "day"
            first_day = now_local.replace(
                hour=0, minute=0, second=0, microsecond=0
            ) - timedelta(days=6)
            buckets = [first_day + timedelta(days=i) for i in range(7)]
        elif period == "30d":
            grain = "day"
            first_day = now_local.replace(
                hour=0, minute=0, second=0, microsecond=0
            ) - timedelta(days=29)
            buckets = [first_day + timedelta(days=i) for i in range(30)]
        else:
            grain = "month"
            first_month = self._month_start(now_local)
            buckets = [first_month]
            for _ in range(11):
                buckets.insert(0, self._previous_month(buckets[0]))

        start_utc = buckets[0].astimezone(timezone.utc).replace(tzinfo=None)
        end_utc = now_local.astimezone(timezone.utc).replace(tzinfo=None)

        # TIMESTAMP columns in this project store naive UTC values. Convert them
        # to Kyiv local time in SQL before truncating into chart buckets.
        def grouped_counts(session: Session, model: Type[BaseTable]) -> Dict[datetime, int]:
            local_created_at = func.timezone(
                "Europe/Kyiv", func.timezone("UTC", model.created_at)
            )
            bucket_expr = func.date_trunc(grain, local_created_at)
            rows = (
                session.query(bucket_expr.label("bucket"), func.count(model.id))
                .filter(
                    model.created_at >= start_utc,
                    model.created_at < end_utc,
                )
                .group_by(bucket_expr)
                .all()
            )
            result: Dict[datetime, int] = {}
            for bucket, count in rows:
                if isinstance(bucket, datetime):
                    result[bucket.replace(tzinfo=None)] = int(count or 0)
            return result

        with Session(self.engine) as session:
            total_users = int(
                session.query(func.count(UsersTable.id)).scalar() or 0
            )
            approved_users = int(
                session.query(func.count(UsersTable.id))
                .filter(UsersTable.is_approved.is_(True))
                .scalar() or 0
            )
            pending_users = int(
                session.query(func.count(UsersTable.id))
                .filter(UsersTable.moderation_status == "pending")
                .scalar() or 0
            )
            starts_total = int(
                session.query(func.count(BotStartTable.id)).scalar() or 0
            )
            forbidden_events_total = int(
                session.query(func.count(BotForbiddenEventTable.id)).scalar() or 0
            )
            legacy_forbidden_total = int(
                session.query(MetricTable.value)
                .filter(MetricTable.name == "bot_blocked")
                .scalar() or 0
            )

            profiles = grouped_counts(session, UsersTable)
            starts = grouped_counts(session, BotStartTable)
            forbidden = grouped_counts(session, BotForbiddenEventTable)

        labels: list[str] = []
        profile_values: list[int] = []
        start_values: list[int] = []
        forbidden_values: list[int] = []
        for bucket in buckets:
            key = bucket.replace(tzinfo=None)
            if period == "24h":
                labels.append(bucket.strftime("%H:%M"))
            elif period == "all":
                labels.append(bucket.strftime("%m.%y"))
            else:
                labels.append(bucket.strftime("%d.%m"))
            profile_values.append(profiles.get(key, 0))
            start_values.append(starts.get(key, 0))
            forbidden_values.append(forbidden.get(key, 0))

        return {
            "updated_at": now_local.strftime("%d.%m.%Y %H:%M"),
            "total_users": total_users,
            "approved_users": approved_users,
            "pending_users": pending_users,
            "starts_total": starts_total,
            "forbidden_total": max(legacy_forbidden_total, forbidden_events_total),
            "profiles": profile_values,
            "starts": start_values,
            "forbidden": forbidden_values,
            "labels": labels,
        }


def _cache_synchronized(method):
    @wraps(method)
    def wrapped(self, *args, **kwargs):
        with self._cache_lock:
            return method(self, *args, **kwargs)
    return wrapped


class UsersRepository(Repository[UsersTable]):
    """Кэш анкет на 15 секунд: get_by_user_id вызывается почти в каждом хендлере."""

    _CACHE_TTL = 15.0
    _MISS_TTL = 2.0  # отсутствие пользователя кэшируем коротко
    _MAX_CACHE = 4096

    def __init__(self, engine: Engine):
        super().__init__(engine, UsersTable)
        self._cache: dict[int, tuple[float, Optional[UsersTable]]] = OrderedDict()
        self._id_to_user_id: dict[int, int] = {}
        self._cache_lock = threading.RLock()

    @_cache_synchronized
    def _user_id_by_id(self, id: int) -> int | None:
        if id in self._id_to_user_id:
            return self._id_to_user_id[id]
        with Session(self.engine) as s:
            user_id = s.query(UsersTable.user_id).filter(
                UsersTable.id == id
            ).scalar()
        return user_id

    @_cache_synchronized
    def _invalidate_user(self, user_id: int | None, id: int | None = None) -> None:
        if user_id is None:
            self._cache.clear()
            self._id_to_user_id.clear()
            return
        old = self._cache.pop(user_id, None)
        if old and old[1] is not None:
            self._id_to_user_id.pop(old[1].id, None)
        if id is not None:
            self._id_to_user_id.pop(id, None)

    def create(self, **fields) -> int:
        with self.engine.begin() as conn:
            result = conn.execute(pg_insert(UsersTable).values(**fields).returning(UsersTable.id)).scalar_one()
            record(conn, "profile", fields["user_id"])
        user_id = fields.get("user_id")
        self._invalidate_user(user_id)
        return result

    def update(self, id: int, **fields) -> bool:
        user_id = self._user_id_by_id(id)
        result = super().update(id, **fields)
        self._invalidate_user(user_id, id)
        return result

    def delete(self, id: int) -> bool:
        with self.engine.begin() as conn:
            user_id = conn.execute(
                UsersTable.__table__.delete().where(UsersTable.id == id).returning(UsersTable.user_id)
            ).scalar_one_or_none()
            if user_id is None:
                return False
            forget(conn, user_id)
            record(conn, "deleted")
        self._invalidate_user(user_id, id)
        return True

    @_cache_synchronized
    def get_by_user_ids(self, user_ids: list[int]) -> dict[int, UsersTable]:
        """Одним запросом достаёт всех кандидатов, минуя N+1."""
        if not user_ids:
            return {}
        now = time.monotonic()
        self._prune_cache(now)
        result: dict[int, UsersTable] = {}
        missing: list[int] = []
        for user_id in user_ids:
            cached = self._cache.get(user_id)
            if cached and now - cached[0] < self._CACHE_TTL and cached[1] is not None:
                result[user_id] = cached[1]
                self._cache.move_to_end(user_id)
            else:
                missing.append(user_id)
        if missing:
            with Session(self.engine) as s:
                rows = s.query(UsersTable).filter(
                    UsersTable.user_id.in_(missing)
                ).all()
            for user in rows:
                result[user.user_id] = user
                self._remember(user.user_id, user, now)
        return result

    def _prune_cache(self, now):
        for user_id, (at, user) in list(self._cache.items()):
            if now - at >= (self._CACHE_TTL if user is not None else self._MISS_TTL):
                self._invalidate_user(user_id)

    def _remember(self, user_id, user, now):
        self._invalidate_user(user_id)
        while len(self._cache) >= self._MAX_CACHE:
            self._invalidate_user(next(iter(self._cache)))
        self._cache[user_id] = (now, user)
        if user is not None:
            self._id_to_user_id[user.id] = user_id

    @_cache_synchronized
    def get_by_user_id(self, user_id: int) -> Optional[UsersTable]:
        """Находит пользователя по telegram user_id, кэшируя результат."""
        cached = self._cache.get(user_id)
        now = time.monotonic()
        self._prune_cache(now)
        if cached is not None:
            ttl = self._CACHE_TTL if cached[1] is not None else self._MISS_TTL
            if now - cached[0] < ttl:
                self._cache.move_to_end(user_id)
                return cached[1]

        with Session(self.engine) as s:
            user = s.query(UsersTable).filter(
                UsersTable.user_id == user_id
            ).first()
        self._remember(user_id, user, now)
        return user

class AdminRepository(Repository[AdminTable]):
    def __init__(self, engine: Engine):
        super().__init__(engine, AdminTable)
        
class MediaRepository(Repository[MediaTable]):
    """Файлы анкеты меняются редко, но читаются при каждом показе карточки."""

    def __init__(self, engine: Engine):
        super().__init__(engine, MediaTable)
        self._cache: dict[int, List[MediaTable]] = {}

    def list(
        self,
        *,
        limit: int = 100,
        offset: int = 0,
        order_by: Optional[Any] = None,
        **filters: Any,
    ) -> List[MediaTable]:
        user_id = filters.get("user_id")
        if user_id is not None and len(filters) == 1:
            if user_id not in self._cache:
                self._cache[user_id] = super().list(
                    limit=10000, user_id=user_id
                )
            return self._cache[user_id][offset:offset + limit]
        return super().list(
            limit=limit, offset=offset, order_by=order_by, **filters
        )

    def create(self, **fields) -> int:
        result = super().create(**fields)
        self._cache.clear()
        return result

    def update(self, id: int, **fields) -> bool:
        result = super().update(id, **fields)
        self._cache.clear()
        return result

    def delete(self, id: int) -> bool:
        result = super().delete(id)
        self._cache.clear()
        return result


class CityRepository(Repository[CityTable]):
    """Города меняются редко — держим их в памяти, сбрасывая при upsert."""

    _MAX_CACHE = 5000

    def __init__(self, engine: Engine):
        super().__init__(engine, CityTable)
        self._by_norm: dict[str, Optional[CityTable]] = {}
        self._by_name: dict[str, Optional[CityTable]] = {}

    def _trim(self) -> None:
        if len(self._by_norm) > self._MAX_CACHE:
            self._by_norm.clear()
        if len(self._by_name) > self._MAX_CACHE:
            self._by_name.clear()

    def get_by_norm(self, norm: str) -> Optional[CityTable]:
        if norm in self._by_norm:
            return self._by_norm[norm]
        with Session(self.engine) as s:
            city = s.query(CityTable).filter(CityTable.norm == norm).first()
        self._by_norm[norm] = city
        self._trim()
        return city

    def get_by_name(self, name: str) -> Optional[CityTable]:
        if name in self._by_name:
            return self._by_name[name]
        with Session(self.engine) as s:
            city = s.query(CityTable).filter(CityTable.name == name).first()
        self._by_name[name] = city
        self._trim()
        return city

    def missing_centers(self):
        with Session(self.engine) as s:
            return s.execute(text('''
                SELECT DISTINCT ON (lower(c.name)) c.name, c.lat, c.lon
                FROM "Cities" c
                WHERE c.country IS NULL
                  AND EXISTS (SELECT 1 FROM "Users" u WHERE u.city_id IS NULL AND lower(u.city) = lower(c.name))
                  AND NOT EXISTS (SELECT 1 FROM "Cities" v WHERE v.country IS NOT NULL AND lower(v.name) = lower(c.name))
                  AND NOT EXISTS (SELECT 1 FROM "Users" u WHERE u.city_id IS NOT NULL AND lower(u.city) = lower(c.name))
                ORDER BY lower(c.name), c.id
            ''')).all()

    def verified_centers(self, name: str | None = None) -> list[CityTable]:
        # Older rows can contain the location sent by the first visitor.
        with Session(self.engine) as s:
            query = select(CityTable).where(CityTable.country.is_not(None))
            if name:
                query = query.where(func.lower(CityTable.name) == name.lower())
            return list(s.scalars(query))

    def upsert(self, norm: str, name: str, lat: float, lon: float,
               country: str | None = None, region: str | None = None) -> int:
        fields = dict(name=name, lat=lat, lon=lon, country=country, region=region)
        stmt = pg_insert(CityTable).values(norm=norm, **fields).on_conflict_do_update(
            index_elements=[CityTable.norm], set_=fields,
        ).returning(CityTable.id)
        with Session(self.engine) as s, s.begin():
            city_id = s.scalar(stmt)
        self._by_norm.clear()
        self._by_name.clear()
        return city_id


class RateLimitsRepository(Repository[RateLimitTable]):
    def __init__(self, engine: Engine):
        super().__init__(engine, RateLimitTable)

    def hit(self, user_id: int, bucket: int) -> int:
        """Атомарный инкремент счётчика окна, общий для всех инстансов."""
        stmt = (
            pg_insert(RateLimitTable)
            .values(user_id=user_id, bucket=bucket, count=1, last_seen_at=utc_now())
            .on_conflict_do_update(
                index_elements=["user_id", "bucket"],
                set_={
                    "count": RateLimitTable.count + 1,
                    "last_seen_at": utc_now(),
                },
            )
            .returning(RateLimitTable.count)
        )
        with self.engine.begin() as conn:
            return int(conn.execute(stmt).scalar_one())

    def online_count(self, since: datetime) -> int:
        with Session(self.engine) as s:
            return int(
                s.query(func.count(RateLimitTable.user_id.distinct()))
                .filter(RateLimitTable.last_seen_at >= since)
                .scalar()
                or 0
            )

    def cleanup(self, old_bucket: int, older_than: datetime) -> None:
        with Session(self.engine) as s:
            rows = s.query(RateLimitTable).filter(
                RateLimitTable.bucket < old_bucket,
                RateLimitTable.last_seen_at < older_than,
            ).all()
            for row in rows:
                s.delete(row)
            s.commit()


class AnonAccessRepository(Repository[AnonAccessTable]):
    def __init__(self, engine: Engine):
        super().__init__(engine, AnonAccessTable)

    def grant(self, user_id: int, charge_id: str) -> None:
        stmt = (
            pg_insert(AnonAccessTable)
            .values(user_id=user_id, charge_id=charge_id, revoked=False)
            .on_conflict_do_update(
                index_elements=["user_id"],
                set_={
                    "charge_id": charge_id,
                    "revoked": False,
                    "paid_at": utc_now(),
                },
            )
        )
        with self.engine.begin() as conn:
            conn.execute(stmt)

    def has(self, user_id: int) -> bool:
        return bool(
            self.list(user_id=user_id, revoked=False, limit=1)
        )

    def revoke(self, user_id: int) -> None:
        with Session(self.engine) as s:
            row = s.query(AnonAccessTable).filter(
                AnonAccessTable.user_id == user_id
            ).first()
            if row:
                row.revoked = True
                s.commit()


class AdminActionsRepository(Repository[AdminActionTable]):
    def __init__(self, engine: Engine):
        super().__init__(engine, AdminActionTable)

    def log(
        self,
        actor_id: int,
        action: str,
        target_id: int | None = None,
        details: str | None = None,
    ) -> None:
        self.create(
            actor_id=actor_id,
            action=action,
            target_id=target_id,
            details=details,
        )


class ComplaintsRepository(Repository[ComplaintTable]):
    def __init__(self, engine: Engine):
        super().__init__(engine, ComplaintTable)

    def claim_next(self, complaint_type: int, admin_id: int):
        """Атомарно взять следующую жалобу: два админа не получат одну и ту же."""
        with Session(self.engine, expire_on_commit=False) as s:
            complaint = (
                s.query(ComplaintTable)
                .filter(
                    ComplaintTable.status == 0,
                    ComplaintTable.complaint_type == complaint_type,
                )
                .order_by(ComplaintTable.id)
                .with_for_update(skip_locked=True)
                .first()
            )
            if not complaint:
                return None
            complaint.status = 1
            complaint.admin_id = admin_id
            complaint.claimed_at = utc_now()
            s.commit()
            return complaint

    def get_by_admin_message_id(
        self, admin_message_id: int, admin_id: int | None = None
    ) -> Optional[ComplaintTable]:
        # message_id уникален только внутри чата: у двух админов номера
        # сообщений совпадают, поэтому без admin_id ответ уходит не туда.
        with Session(self.engine) as s:
            query = s.query(ComplaintTable).filter(
                ComplaintTable.admin_message_id == admin_message_id
            )
            if admin_id is not None:
                query = query.filter(ComplaintTable.admin_id == admin_id)
            return query.first()

    def count_recent_by_target(self, target_id: int, since: datetime) -> int:
        with Session(self.engine) as s:
            return int(
                s.query(func.count(ComplaintTable.id)).filter(
                    ComplaintTable.target_user_id == target_id,
                    ComplaintTable.created_at >= since,
                ).scalar()
                or 0
            )

    def count_recent_by_user(self, user_id: int, since: datetime) -> int:
        with Session(self.engine) as s:
            return int(
                s.query(func.count(ComplaintTable.id)).filter(
                    ComplaintTable.user_id == user_id,
                    ComplaintTable.created_at >= since,
                ).scalar()
                or 0
            )

    # --- очередь ИИ-проверки жалоб (DeepSeek через браузер) ---
    def enqueue_ai(self, complaint_id: int, text: str = "") -> None:
        with Session(self.engine) as s:
            row = s.get(ComplaintTable, complaint_id)
            if row:
                row.ai_status = "pending"
                row.ai_error = None
                row.ai_input = text[:4000]
                s.commit()

    def list_ai_pending(self, limit: int = 5) -> List[ComplaintTable]:
        with Session(self.engine, expire_on_commit=False) as s:
            return (
                s.query(ComplaintTable)
                .filter(ComplaintTable.ai_status == "pending")
                .order_by(ComplaintTable.id)
                .limit(limit)
                .with_for_update(skip_locked=True)
                .all()
            )

    def mark_ai_processing(self, complaint_id: int) -> bool:
        with self.engine.begin() as conn:
            return conn.execute(ComplaintTable.__table__.update().where(
                ComplaintTable.id == complaint_id, ComplaintTable.ai_status == "pending",
            ).values(ai_status="processing", ai_attempts=ComplaintTable.ai_attempts + 1)
                .returning(ComplaintTable.id)).first() is not None

    def save_ai_result(self, complaint_id: int, verdict: str, reason: str) -> None:
        with Session(self.engine) as s:
            row = s.get(ComplaintTable, complaint_id)
            if row:
                row.ai_status = "done"
                row.ai_verdict = verdict[:200]
                row.ai_reason = reason[:2000]
                row.ai_reviewed_at = utc_now()
                row.ai_error = None
                s.commit()

    def fail_ai(self, complaint_id: int, error: str, max_attempts: int) -> None:
        with Session(self.engine) as s:
            row = s.get(ComplaintTable, complaint_id)
            if not row:
                return
            row.ai_error = error[:1000]
            if (row.ai_attempts or 0) >= max_attempts:
                row.ai_status = "failed"
            else:
                row.ai_status = "pending"
            s.commit()

    def reset_stale_ai(self) -> None:
        with Session(self.engine) as s:
            for row in s.query(ComplaintTable).filter(
                ComplaintTable.ai_status == "processing"
            ).all():
                row.ai_status = "pending"
            s.commit()


class SwipesRepository(Repository[SwipeTable]):
    def __init__(self, engine: Engine):
        super().__init__(engine, SwipeTable)

    def list_incoming_likes(
        self, user_id: int, limit: int = 100, offset: int = 0
    ) -> List[SwipeTable]:
        with Session(self.engine) as s:
            query = (
                s.query(SwipeTable)
                .filter(
                    SwipeTable.target_user_id == user_id,
                    SwipeTable.action == 1,
                )
                .order_by(SwipeTable.created_at.desc())
            )
            return query.offset(offset).limit(limit).all()

    def incoming_like_candidates(
        self, user_id: int, limit: int = 30
    ) -> List[SwipeTable]:
        """Входящие лайки одним запросом: без мэтчей, блокировок и выключенных анкет."""
        with Session(self.engine) as s:
            outgoing = aliased(SwipeTable)
            return (
                s.query(SwipeTable)
                .join(UsersTable, UsersTable.user_id == SwipeTable.user_id)
                .filter(
                    SwipeTable.target_user_id == user_id,
                    SwipeTable.action == 1,
                    SwipeTable.user_id != user_id,
                    UsersTable.is_approved.is_(True),
                    UsersTable.is_enabled.is_(True),
                )
                .outerjoin(
                    MatchTable,
                    or_(
                        and_(
                            MatchTable.first_user_id == user_id,
                            MatchTable.second_user_id == SwipeTable.user_id,
                        ),
                        and_(
                            MatchTable.first_user_id == SwipeTable.user_id,
                            MatchTable.second_user_id == user_id,
                        ),
                    ),
                )
                .filter(MatchTable.id.is_(None))
                .outerjoin(
                    BlockTable,
                    or_(
                        and_(
                            BlockTable.user_id == user_id,
                            BlockTable.blocked_user_id == SwipeTable.user_id,
                        ),
                        and_(
                            BlockTable.user_id == SwipeTable.user_id,
                            BlockTable.blocked_user_id == user_id,
                        ),
                    ),
                )
                .filter(BlockTable.id.is_(None))
                .outerjoin(
                    PersistentBlockTable,
                    or_(
                        and_(
                            PersistentBlockTable.user_id == user_id,
                            PersistentBlockTable.blocked_user_id == SwipeTable.user_id,
                        ),
                        and_(
                            PersistentBlockTable.user_id == SwipeTable.user_id,
                            PersistentBlockTable.blocked_user_id == user_id,
                        ),
                    ),
                )
                .filter(PersistentBlockTable.id.is_(None))
                .filter(~select(outgoing.id).where(
                    outgoing.user_id == user_id,
                    outgoing.target_user_id == SwipeTable.user_id,
                    func.coalesce(outgoing.target_consent_version, outgoing.target_version, 1)
                    == func.coalesce(UsersTable.consent_version, 1),
                ).exists())
                .order_by(SwipeTable.created_at.desc())
                .limit(limit)
                .all()
            )

    def swiped_versions(
        self, user_id: int, target_ids: list[int]
    ) -> dict[int, set[int]]:
        """Версии согласия кандидатов, которые уже свайпнул пользователь."""
        if not target_ids:
            return {}
        with Session(self.engine) as s:
            rows = (
                s.query(
                    SwipeTable.target_user_id,
                    SwipeTable.target_consent_version,
                    SwipeTable.target_version,
                )
                .filter(
                    SwipeTable.user_id == user_id,
                    SwipeTable.target_user_id.in_(target_ids),
                )
                .all()
            )
        result: dict[int, set[int]] = {}
        for target_id, consent_version, version in rows:
            result.setdefault(target_id, set()).add(
                consent_version or version or 1
            )
        return result

    def swipe_keys(self, user_id: int, limit: int = 10000) -> set[tuple[int, int]]:
        """Только нужные колонки для фильтрации кандидатов — без загрузки ORM-объектов."""
        with Session(self.engine) as s:
            rows = (
                s.query(
                    SwipeTable.target_user_id,
                    SwipeTable.target_consent_version,
                    SwipeTable.target_version,
                )
                .filter(SwipeTable.user_id == user_id)
                .limit(limit)
                .all()
            )
        return {(row[0], row[1] or row[2] or 1) for row in rows}

    def get_by_user_target_version(
        self, user_id: int, target_user_id: int, target_version: int
    ) -> Optional[SwipeTable]:
        with Session(self.engine) as s:
            return s.query(SwipeTable).filter(
                SwipeTable.user_id == user_id,
                SwipeTable.target_user_id == target_user_id,
                SwipeTable.target_version == target_version,
            ).first()

    def count_by_user_since(self, user_id: int, since: datetime) -> int:
        with Session(self.engine) as s:
            count = (
                s.query(func.count(SwipeTable.id))
                .filter(
                    SwipeTable.user_id == user_id,
                    SwipeTable.created_at >= since,
                )
                .scalar()
            )
            return int(count or 0)

    def count_by_user(self, user_id: int) -> int:
        with Session(self.engine) as s:
            count = (
                s.query(func.count(SwipeTable.id))
                .filter(SwipeTable.user_id == user_id)
                .scalar()
            )
            return int(count or 0)


class MatchesRepository(Repository[MatchTable]):
    def __init__(self, engine: Engine):
        super().__init__(engine, MatchTable)

    def exists_pair(self, user_a: int, user_b: int) -> bool:
        first, second = sorted((user_a, user_b))
        with Session(self.engine) as s:
            return s.query(MatchTable).filter(
                MatchTable.first_user_id == first,
                MatchTable.second_user_id == second,
            ).first() is not None

    def list_for_user(self, user_id: int, limit: int = 100) -> List[MatchTable]:
        with Session(self.engine) as s:
            return s.query(MatchTable).filter(
                (MatchTable.first_user_id == user_id)
                | (MatchTable.second_user_id == user_id)
            ).order_by(MatchTable.created_at.desc()).limit(limit).all()

    def claim_contact_send(self, match_id: int) -> bool:
        """Атомарно резервирует отправку контактов: True только для первого вызова."""
        with Session(self.engine) as s:
            match = (
                s.query(MatchTable)
                .filter(
                    MatchTable.id == match_id,
                    MatchTable.is_active.is_(True),
                    MatchTable.first_revealed.is_(True),
                    MatchTable.second_revealed.is_(True),
                    MatchTable.contact_sent.is_(False),
                )
                .with_for_update()
                .first()
            )
            if not match:
                return False
            match.contact_sent = True
            record(s, "confirmed", match.first_user_id, peer_id=match.second_user_id)
            s.commit()
            return True

    def deactivate_pair(self, user_a: int, user_b: int) -> int:
        """Закрыть мэтч между двумя пользователями (например, при блокировке)."""
        first, second = sorted((user_a, user_b))
        with Session(self.engine) as s:
            rows = (
                s.query(MatchTable)
                .filter(
                    MatchTable.first_user_id == first,
                    MatchTable.second_user_id == second,
                    MatchTable.is_active.is_(True),
                )
                .all()
            )
            for row in rows:
                row.is_active = False
            s.commit()
            return len(rows)

    def count_active(self) -> int:
        with Session(self.engine) as s:
            return int(
                s.query(func.count(MatchTable.id))
                .filter(MatchTable.is_active.is_(True))
                .scalar()
                or 0
            )

    def count_active_for_user(self, user_id: int) -> int:
        with Session(self.engine) as s:
            return int(
                s.query(func.count(MatchTable.id))
                .filter(
                    (MatchTable.first_user_id == user_id)
                    | (MatchTable.second_user_id == user_id),
                    MatchTable.is_active.is_(True),
                )
                .scalar()
                or 0
            )

    def confirm_reveal(self, match_id: int, user_id: int) -> tuple[bool, int] | None:
        """Отметить согласие на раскрытие контакта. Возвращает (оба подтвердили, другой ID)."""
        with Session(self.engine) as s:
            match = (
                s.query(MatchTable)
                .filter(MatchTable.id == match_id)
                .with_for_update()
                .first()
            )
            if not match or not match.is_active:
                return None
            if match.first_user_id == user_id:
                match.first_revealed = True
                other = match.second_user_id
            elif match.second_user_id == user_id:
                match.second_revealed = True
                other = match.first_user_id
            else:
                return None
            s.commit()
            return match.first_revealed and match.second_revealed, other

    def deactivate_for_user(self, user_id: int) -> int:
        """Закрыть мэтчи при бане/удалении пользователя."""
        with Session(self.engine) as s:
            rows = s.query(MatchTable).filter(
                (MatchTable.first_user_id == user_id)
                | (MatchTable.second_user_id == user_id),
                MatchTable.is_active.is_(True),
            ).all()
            for row in rows:
                row.is_active = False
            s.commit()
            return len(rows)


class BlockRepository(Repository[BlockTable]):
    def __init__(self, engine: Engine):
        super().__init__(engine, BlockTable)

    def _persist(self, user_id: int, blocked_user_id: int) -> None:
        stmt = (
            pg_insert(PersistentBlockTable)
            .values(user_id=user_id, blocked_user_id=blocked_user_id)
            .on_conflict_do_nothing()
        )
        with self.engine.begin() as conn:
            conn.execute(stmt)

    def block(self, user_id: int, blocked_user_id: int) -> bool:
        if user_id == blocked_user_id:
            return False
        with self.engine.begin() as conn:
            inserted = conn.execute(pg_insert(PersistentBlockTable).values(
                user_id=user_id, blocked_user_id=blocked_user_id,
            ).on_conflict_do_nothing().returning(PersistentBlockTable.id)).first()
            conn.execute(pg_insert(BlockTable).values(
                user_id=user_id, blocked_user_id=blocked_user_id,
            ).on_conflict_do_nothing())
            return inserted is not None

    def unblock(self, user_id: int, blocked_user_id: int) -> bool:
        with self.engine.begin() as conn:
            active = conn.execute(BlockTable.__table__.delete().where(
                BlockTable.user_id == user_id, BlockTable.blocked_user_id == blocked_user_id,
            )).rowcount
            persistent = conn.execute(PersistentBlockTable.__table__.delete().where(
                PersistentBlockTable.user_id == user_id, PersistentBlockTable.blocked_user_id == blocked_user_id,
            )).rowcount
            return bool(active or persistent)

    def delete_active_for_user(self, user_id: int) -> None:
        """Удалить только строки с FK перед удалением пользователя."""
        with Session(self.engine) as s:
            rows = s.query(BlockTable).filter(
                (BlockTable.user_id == user_id)
                | (BlockTable.blocked_user_id == user_id)
            ).all()
            for row in rows:
                s.delete(row)
            s.commit()

    def _persistent_pairs(self, user_id: int) -> set[int]:
        with Session(self.engine) as s:
            outgoing = s.query(PersistentBlockTable.blocked_user_id).filter(
                PersistentBlockTable.user_id == user_id
            ).all()
            incoming = s.query(PersistentBlockTable.user_id).filter(
                PersistentBlockTable.blocked_user_id == user_id
            ).all()
        return {row[0] for row in outgoing} | {row[0] for row in incoming}

    def is_blocked(self, first: int, second: int) -> bool:
        with Session(self.engine) as s:
            active = s.query(BlockTable).filter(
                (
                    (BlockTable.user_id == first) & (BlockTable.blocked_user_id == second)
                )
                | (
                    (BlockTable.user_id == second) & (BlockTable.blocked_user_id == first)
                )
            ).first() is not None
            if active:
                return True
            persistent = s.query(PersistentBlockTable).filter(
                (
                    (PersistentBlockTable.user_id == first)
                    & (PersistentBlockTable.blocked_user_id == second)
                )
                | (
                    (PersistentBlockTable.user_id == second)
                    & (PersistentBlockTable.blocked_user_id == first)
                )
            ).first() is not None
        return persistent

    def blocked_by_user(self, user_id: int) -> set[int]:
        with Session(self.engine) as s:
            active = s.scalars(select(BlockTable.blocked_user_id).where(BlockTable.user_id == user_id))
            persistent = s.scalars(select(PersistentBlockTable.blocked_user_id).where(PersistentBlockTable.user_id == user_id))
            return set(active) | set(persistent)

    def related_ids(self, user_id: int) -> set[int]:
        # Только ID, без загрузки ORM-объектов — используется в поиске на каждый запрос
        with Session(self.engine) as s:
            outgoing = s.query(BlockTable.blocked_user_id).filter(
                BlockTable.user_id == user_id
            ).all()
            incoming = s.query(BlockTable.user_id).filter(
                BlockTable.blocked_user_id == user_id
            ).all()
        return (
            {row[0] for row in outgoing}
            | {row[0] for row in incoming}
            | self._persistent_pairs(user_id)
        )


class MetricsRepository(Repository[MetricTable]):
    """Счётчики копятся в памяти и сбрасываются в БД пачкой раз в N секунд."""

    def __init__(self, engine: Engine):
        super().__init__(engine, MetricTable)
        self._pending: dict[str, int] = {}
        self._lock = threading.Lock()

    def increment(self, name: str, amount: int = 1) -> None:
        with self._lock:
            self._pending[name] = self._pending.get(name, 0) + amount

    def claim_alert(self, name: str, now: int, interval: int) -> bool:
        """Атомарно резервирует отправку алерта: True только если прошло interval."""
        stmt = (
            pg_insert(MetricTable)
            .values(name=name, value=now)
            .on_conflict_do_update(
                index_elements=["name"],
                set_={"value": now},
                where=(MetricTable.value < now - interval),
            )
            .returning(MetricTable.id)
        )
        with self.engine.begin() as conn:
            return conn.execute(stmt).scalar_one_or_none() is not None

    def flush(self) -> None:
        with self._lock:
            pending = self._pending
            self._pending = {}
        if not pending:
            return
        try:
            with self.engine.begin() as conn:
                for name, value in pending.items():
                    conn.execute(
                        pg_insert(MetricTable)
                        .values(name=name, value=value)
                        .on_conflict_do_update(
                            index_elements=["name"],
                            set_={"value": MetricTable.value + value},
                        )
                    )
        except Exception:
            # Keep events in memory when PostgreSQL is temporarily unavailable.
            # Merge with increments that arrived while the failed flush was running.
            with self._lock:
                for name, value in pending.items():
                    self._pending[name] = self._pending.get(name, 0) + value
            raise

    def get_all(self) -> Dict[str, int]:
        with self._lock:
            pending = dict(self._pending)
        with Session(self.engine) as s:
            # Служебные метки времени алертов — не пользовательские счётчики
            result = {
                row.name: row.value
                for row in s.query(MetricTable).all()
                if not row.name.startswith("alert_")
            }
        for name, value in pending.items():
            result[name] = result.get(name, 0) + value
        return result


class ConsentRepository(Repository[ConsentTable]):
    def __init__(self, engine: Engine):
        super().__init__(engine, ConsentTable)

    def accept(self, user_id: int, document: str) -> None:
        """Идемпотентно записать факт принятия документа пользователем."""
        stmt = (
            pg_insert(ConsentTable)
            .values(user_id=user_id, document=document)
            .on_conflict_do_nothing()
        )
        with self.engine.begin() as conn:
            conn.execute(stmt)

    def has(self, user_id: int, document: str) -> bool:
        return self.count(user_id=user_id, document=document) > 0

    def has_any(self, user_id: int) -> bool:
        return self.count(user_id=user_id) > 0


class OutboxRepository(Repository[OutboxTable]):
    def __init__(self, engine: Engine):
        super().__init__(engine, OutboxTable)

    def enqueue(self, entity_id: int, operation: str, entity_type: str = "user") -> int:
        return self.create(
            entity_type=entity_type,
            entity_id=entity_id,
            operation=operation,
            status="pending",
            attempts=0,
        )

    def claim_batch(self, limit: int = 20) -> List[OutboxTable]:
        with Session(self.engine, expire_on_commit=False) as s:
            now = utc_now()
            s.query(OutboxTable).filter(
                OutboxTable.status == "processing",
                or_(OutboxTable.lease_until.is_(None), OutboxTable.lease_until <= now),
            ).update({"status": "pending", "lease_until": None, "lease_token": None}, synchronize_session=False)
            earlier = aliased(OutboxTable)
            rows = (
                s.query(OutboxTable)
                .filter(OutboxTable.status.in_(("pending", "failed")),
                        or_(OutboxTable.retry_at.is_(None), OutboxTable.retry_at <= now))
                # At most one unfinished event for an entity, in commit order.
                .filter(~select(earlier.id).where(
                    earlier.entity_type == OutboxTable.entity_type,
                    earlier.entity_id == OutboxTable.entity_id,
                    earlier.id < OutboxTable.id,
                    earlier.status.in_(("pending", "processing", "failed")),
                ).exists())
                .order_by(OutboxTable.id)
                .limit(limit)
                .with_for_update(skip_locked=True)
                .all()
            )
            for row in rows:
                row.status = "processing"
                row.lease_until = now + timedelta(minutes=5)
                row.lease_token = uuid.uuid4().hex
                # Replay current desired state; an old delete cannot delete a recreated profile.
                if row.entity_type == "user":
                    exists = s.scalar(select(UsersTable.id).where(UsersTable.user_id == row.entity_id))
                    row.operation = "index" if exists is not None else "delete"
            s.commit()
            return rows

    def mark_done(self, event_id: int, lease_token: str | None = None) -> None:
        with Session(self.engine) as s:
            query = s.query(OutboxTable).filter(OutboxTable.id == event_id, OutboxTable.status == "processing")
            if lease_token is not None:
                query = query.filter(OutboxTable.lease_token == lease_token)
            query.update({"status": "done", "lease_until": None, "lease_token": None}, synchronize_session=False)
            s.commit()

    def mark_failed(self, event_id: int, error: str, lease_token: str | None = None) -> None:
        with Session(self.engine) as s:
            row = s.scalar(select(OutboxTable).where(OutboxTable.id == event_id).with_for_update())
            if not row or row.status != "processing" or (lease_token is not None and row.lease_token != lease_token):
                return
            row.attempts = (row.attempts or 0) + 1
            row.last_error = error[:1000]
            row.status = "pending"
            row.retry_at = utc_now() + timedelta(seconds=min(300, 2 ** min(row.attempts, 9)))
            row.lease_until = None
            row.lease_token = None
            s.commit()

    def reset_stale(self) -> None:
        with Session(self.engine) as s:
            rows = s.query(OutboxTable).filter(
                OutboxTable.status == "processing",
                or_(OutboxTable.lease_until.is_(None), OutboxTable.lease_until <= utc_now()),
            ).all()
            for row in rows:
                row.status = "pending"
                row.lease_until = None
                row.lease_token = None
            s.commit()


class ViewsRepository(Repository[ViewTable]):
    def __init__(self, engine: Engine):
        super().__init__(engine, ViewTable)

    def reserve(
        self,
        user_id: int,
        target_user_id: int,
        limit: int | None,
        since: datetime | None,
        target_consent_version: int | None = None,
    ) -> str | None:
        """Атомарно резервирует показ. Возвращает impression_id или None, если квота исчерпана."""
        with self.engine.begin() as conn:
            self.lock_viewer(conn, user_id)
            if target_consent_version is None:
                target_consent_version = conn.scalar(
                    select(UsersTable.consent_version).where(UsersTable.user_id == target_user_id)
                )
            return self.reserve_locked(conn, user_id, target_user_id, limit, since, target_consent_version)

    @staticmethod
    def lock_viewer(conn, user_id):
        conn.execute(text('SELECT pg_advisory_xact_lock(:key)'), {'key': user_id})

    def reserve_locked(self, conn, user_id, target_user_id, limit, since, target_consent_version):
        if limit is not None:
            count = conn.scalar(func.count(ViewTable.id).select().where(
                ViewTable.user_id == user_id, ViewTable.created_at >= since,
            ))
            if count >= limit:
                return None
        # 22 ASCII characters leave room for the action, search mode and Telegram ID.
        impression_id = token_urlsafe(16)
        conn.execute(self.model.__table__.insert().values(
            user_id=user_id, target_user_id=target_user_id, impression_id=impression_id,
            target_consent_version=target_consent_version, created_at=utc_now(),
        ))
        return impression_id

    def viewed_from(self, user_id: int, target_ids: list[int]) -> set[int]:
        """Какие из переданных кандидатов уже показывались пользователю."""
        if not target_ids:
            return set()
        with Session(self.engine) as s:
            rows = (
                s.query(ViewTable.target_user_id)
                .filter(
                    ViewTable.user_id == user_id,
                    ViewTable.target_user_id.in_(target_ids),
                )
                .all()
            )
        return {row[0] for row in rows}

    def target_ids(self, user_id: int, limit: int = 10000) -> set[int]:
        """IDs уже показанных анкет без загрузки целых строк."""
        with Session(self.engine) as s:
            rows = (
                s.query(ViewTable.target_user_id)
                .filter(ViewTable.user_id == user_id)
                .limit(limit)
                .all()
            )
        return {row[0] for row in rows}

    def release(self, impression_id: str) -> None:
        """Возвращает квоту, если анкету не удалось показать."""
        with Session(self.engine) as s:
            row = s.query(ViewTable).filter(
                ViewTable.impression_id == impression_id
            ).first()
            if row:
                s.delete(row)
                s.commit()

    def belongs(self, impression_id: str, user_id: int, target_user_id: int) -> bool:
        with Session(self.engine) as s:
            return s.query(ViewTable).filter(
                ViewTable.impression_id == impression_id,
                ViewTable.user_id == user_id,
                ViewTable.target_user_id == target_user_id,
            ).first() is not None

    def count_by_user_since(self, user_id: int, since: datetime) -> int:
        with Session(self.engine) as s:
            count = (
                s.query(func.count(ViewTable.id))
                .filter(
                    ViewTable.user_id == user_id,
                    ViewTable.created_at >= since,
                )
                .scalar()
            )
            return int(count or 0)


class PaymentsRepository(PaymentOperations, Repository[PaymentTable]):
    def __init__(self, engine: Engine):
        super().__init__(engine, PaymentTable)

    def get_by_invoice_id(self, invoice_id: int) -> Optional[PaymentTable]:
        with Session(self.engine) as s:
            return s.query(PaymentTable).filter(PaymentTable.invoice_id == invoice_id).first()

    def get_by_charge_id(self, charge_id: str) -> Optional[PaymentTable]:
        with Session(self.engine) as s:
            return s.query(PaymentTable).filter(
                PaymentTable.charge_id == charge_id
            ).first()
