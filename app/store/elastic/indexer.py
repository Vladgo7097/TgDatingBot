import time
import threading
import uuid

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from config import ELASTIC_INDEX
from store.elastic.client import get_client
from utilits.city import normalize_city_key
from utilits.dt import utc_now
from telegram.utilits.custom_emoji import plain_text


_INDEX_CHECK_TTL = 60.0
_last_index_check = 0.0
_index_lock = threading.Lock()


def ensure_index() -> None:
    """Проверка mapping — раз в минуту, а не на каждый запрос к поиску."""
    global _last_index_check
    now = time.monotonic()
    if _last_index_check and now - _last_index_check < _INDEX_CHECK_TTL:
        return
    with _index_lock:
        _ensure_index()


def _ensure_index() -> None:
    global _last_index_check
    if _last_index_check and time.monotonic() - _last_index_check < _INDEX_CHECK_TTL:
        return
    client = get_client()
    if client.indices.exists(index=ELASTIC_INDEX):
        mapping = client.indices.get_mapping(index=ELASTIC_INDEX)
        properties = next(iter(mapping.values()), {}).get("mappings", {}).get("properties", {})
        user_id_type = properties.get("user_id", {}).get("type")
        city_norm_type = properties.get("city_norm", {}).get("type")
        if user_id_type != "long" or city_norm_type != "keyword":
            pass  # Populate a replacement completely before the atomic alias switch.
        else:
            _last_index_check = time.monotonic()
            return
    replacement = f"{ELASTIC_INDEX}-v2-{uuid.uuid4().hex}"
    client.indices.create(
        index=replacement,
        mappings={
            "properties": {
                "user_id": {"type": "long"},
                "name": {"type": "text"},
                "age": {"type": "integer"},
                "city": {"type": "keyword"},
                "city_norm": {"type": "keyword"},
                "sex": {"type": "boolean"},
                "text": {"type": "text"},
                "is_approved": {"type": "boolean"},
                "is_enabled": {"type": "boolean"},
                "profile_version": {"type": "integer"},
                "updated_at": {"type": "date"},
            }
        },
    )
    try:
        _populate_and_switch(client, replacement)
    except Exception:
        # Remove only this attempt's unpublished index. A successful alias switch
        # can precede a DB commit error, in which case the live index must stay.
        aliases = client.indices.get_alias(name=ELASTIC_INDEX) if client.indices.exists_alias(name=ELASTIC_INDEX) else {}
        if replacement not in aliases:
            client.indices.delete(index=replacement)
        raise
    _last_index_check = time.monotonic()


def _populate_and_switch(client, replacement):
    from store import Store
    from store.models import OutboxTable

    # Keep durable reconciliation events for every copied profile, including a
    # profile deleted while the snapshot is being copied. The worker also takes
    # this advisory lock before touching ES, so it cannot acknowledge old-index
    # events during the alias switch.
    with Store.engine.begin() as conn:
        conn.execute(text("SELECT pg_advisory_xact_lock(73489, 1205)"))
        with Session(bind=conn) as session:
            for user in session.scalars(select(UsersTable).order_by(UsersTable.id).execution_options(yield_per=500)):
                client.index(index=replacement, id=user.user_id, document=_document(user))
                conn.execute(OutboxTable.__table__.insert().values(
                    entity_type="user", entity_id=user.user_id, operation="index", status="pending", attempts=0,
                ))
        client.indices.refresh(index=replacement)
        actions = []
        if client.indices.exists(index=ELASTIC_INDEX):
            if client.indices.exists_alias(name=ELASTIC_INDEX):
                aliases = client.indices.get_alias(name=ELASTIC_INDEX)
                actions.extend({"remove": {"index": index, "alias": ELASTIC_INDEX}} for index in aliases)
            else:
                actions.append({"remove_index": {"index": ELASTIC_INDEX}})
        actions.append({"add": {"index": replacement, "alias": ELASTIC_INDEX}})
        client.indices.update_aliases(actions=actions)


from store.models import UsersTable


def _document(user: UsersTable) -> dict:
    return {
        "user_id": int(user.user_id),
        "name": plain_text(user.name),
        "age": user.age,
        "city": plain_text(user.city),
        "city_norm": normalize_city_key(user.city),
        "sex": bool(user.sex),
        "text": plain_text(user.text),
        "is_approved": bool(user.is_approved),
        "is_enabled": bool(user.is_enabled),
        "profile_version": user.profile_version or 1,
        "updated_at": utc_now().isoformat(),
    }

def index_profile(user: UsersTable) -> None:
    _reconcile_profile(user.user_id)


def delete_profile(user_id: int) -> None:
    """Reconcile SQL state, including a profile recreated after this event."""
    _reconcile_profile(user_id)


def _reconcile_profile(user_id: int) -> None:
    ensure_index()
    from store import Store

    with Session(Store.engine) as session, session.begin():
        session.execute(text("SELECT pg_advisory_xact_lock(73489, 1205)"))
        user = session.scalar(select(UsersTable).where(UsersTable.user_id == user_id))
        client = get_client()
        if user and user.is_enabled and user.is_approved:
            client.index(index=ELASTIC_INDEX, id=user_id, document=_document(user))
        else:
            _delete_document(client, user_id)


def _delete_document(client, user_id: int) -> None:
    try:
        client.delete(index=ELASTIC_INDEX, id=user_id)
    except Exception as exc:
        # 404 — документ уже удалён, это успех. Все остальные ошибки нужно
        # вернуть в outbox, иначе анкета останется в поиске после удаления.
        status = getattr(exc, "status_code", None)
        if status is None:
            meta = getattr(exc, "meta", None)
            status = getattr(meta, "status", None)
        if status != 404:
            raise
