import time

from config import ELASTIC_INDEX
from store.elastic.client import get_client
from utilits.city import normalize_city_key
from utilits.dt import utc_now
from telegram.utilits.custom_emoji import plain_text


_INDEX_CHECK_TTL = 60.0
_last_index_check = 0.0


def ensure_index() -> None:
    """Проверка mapping — раз в минуту, а не на каждый запрос к поиску."""
    global _last_index_check
    now = time.monotonic()
    if _last_index_check and now - _last_index_check < _INDEX_CHECK_TTL:
        return
    client = get_client()
    if client.indices.exists(index=ELASTIC_INDEX):
        mapping = client.indices.get_mapping(index=ELASTIC_INDEX)
        properties = mapping.get(ELASTIC_INDEX, {}).get("mappings", {}).get("properties", {})
        user_id_type = properties.get("user_id", {}).get("type")
        city_norm_type = properties.get("city_norm", {}).get("type")
        if user_id_type != "long" or city_norm_type != "keyword":
            client.indices.delete(index=ELASTIC_INDEX)
        else:
            _last_index_check = time.monotonic()
            return
    client.indices.create(
        index=ELASTIC_INDEX,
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
    _last_index_check = time.monotonic()


from store.models import UsersTable


def index_profile(user: UsersTable) -> None:
    ensure_index()
    doc = {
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
    client = get_client()
    client.index(index=ELASTIC_INDEX, id=user.user_id, document=doc)


def delete_profile(user_id: int) -> None:
    """Удалить анкету из индекса Elasticsearch."""
    client = get_client()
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
