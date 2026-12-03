import re
from datetime import datetime
from typing import Optional


from config import ELASTIC_INDEX
from store import Store
from store.models import UsersTable
from store.elastic.client import get_client
from store.elastic.indexer import ensure_index
from utilits.city import _haversine_km, get_nearest_cities, normalize_city_key
from utilits.dt import utc_now


def _tokens(text: str | None) -> set[str]:
    return set(re.findall(r"[а-яa-z0-9]{4,}", (text or "").lower()))


def _candidate_score(viewer, source: dict) -> float:
    """Простое ранжирование: близость возраста, город, интересы, свежесть."""
    score = 0.0

    age = int(source.get("age") or 0)
    score += max(0.0, 10.0 - abs(age - (viewer.age or 0)) * 2.0)

    city_norm = source.get("city_norm") or normalize_city_key(source.get("city"))
    viewer_city = Store.city.get_by_norm(normalize_city_key(viewer.city))
    candidate_city = Store.city.get_by_norm(city_norm) if city_norm else None

    if city_norm == normalize_city_key(viewer.city):
        score += 12.0
    elif city_norm:
        score += 4.0

    # «5 метров» на практике — реальная близость городов по координатам
    if viewer_city and candidate_city:
        distance_km = _haversine_km(
            float(viewer_city.lat),
            float(viewer_city.lon),
            float(candidate_city.lat),
            float(candidate_city.lon),
        )
        score += max(0.0, 10.0 - distance_km / 10.0)

    score += min(10.0, len(_tokens(viewer.text) & _tokens(source.get("text"))) * 2.0)

    updated_at = source.get("updated_at")
    if updated_at:
        try:
            days = (utc_now() - datetime.fromisoformat(updated_at)).days
            score += max(0.0, 8.0 - days)
        except (ValueError, TypeError):
            pass

    return score


def _build_city_filter(cities: list[str]) -> dict:
    norms = [normalize_city_key(city) for city in cities if normalize_city_key(city)]
    if len(norms) == 1:
        return {"term": {"city_norm": norms[0]}}
    if norms:
        return {"terms": {"city_norm": norms}}
    if len(cities) == 1:
        return {"term": {"city": cities[0]}}
    return {"terms": {"city": cities}}


PAGE_SIZE = 50
MAX_PAGES = 6


def _sex_filter(viewer) -> dict | None:
    preference = getattr(viewer, "find_sex", None)
    if preference == "male":
        return {"term": {"sex": True}}
    if preference == "female":
        return {"term": {"sex": False}}
    if preference == "any":
        return None
    return {"term": {"sex": not viewer.sex}}


def _search_candidates(
    viewer,
    min_age: int,
    max_age: int,
    cities: list[str] | None = None,
    search_after: list | None = None,
) -> list[dict]:
    cities = cities or [viewer.city]
    city_filter = _build_city_filter(cities)
    must_filters = [
        city_filter,
        {"term": {"is_approved": True}},
        {"term": {"is_enabled": True}},
        {"range": {"age": {"gte": min_age, "lte": max_age}}},
    ]
    sex_filter = _sex_filter(viewer)
    if sex_filter:
        must_filters.append(sex_filter)

    body = {
        "size": PAGE_SIZE,
        "query": {
            "bool": {
                "must": must_filters,
                "must_not": [{"term": {"user_id": viewer.user_id}}],
            }
        },
        "sort": [{"user_id": "asc"}],
    }
    if search_after:
        body["search_after"] = search_after

    client = get_client()
    resp = client.search(index=ELASTIC_INDEX, body=body)
    return resp.get("hits", {}).get("hits", [])


def _fetch_candidates(
    viewer, min_age: int, max_age: int, cities: list[str] | None
) -> list[dict]:
    """Листаем ES через search_after, пока не найдём достаточно кандидатов."""
    result: list[dict] = []
    after: list | None = None
    for _ in range(MAX_PAGES):
        hits = _search_candidates(viewer, min_age, max_age, cities, after)
        if not hits:
            break
        result.extend(hits)
        if len(hits) < PAGE_SIZE:
            break
        after = hits[-1].get("sort")
        if not after:
            break
    return result


def _search_nearest_by_age(viewer, cities: list[str] | None = None) -> list[dict]:
    cities = cities or [viewer.city]
    city_filter = _build_city_filter(cities)
    must_filters = [
        city_filter,
        {"term": {"is_approved": True}},
        {"term": {"is_enabled": True}},
    ]
    sex_filter = _sex_filter(viewer)
    if sex_filter:
        must_filters.append(sex_filter)

    body = {
        "size": 50,
        "query": {
            "bool": {
                "must": must_filters,
                "must_not": [{"term": {"user_id": viewer.user_id}}],
            }
        },
        "sort": [
            {
                "_script": {
                    "type": "number",
                    "script": {
                        "source": "Math.abs(doc['age'].value - params.age)",
                        "params": {"age": viewer.age},
                    },
                    "order": "asc",
                }
            }
        ],
    }

    client = get_client()
    resp = client.search(index=ELASTIC_INDEX, body=body)
    return resp.get("hits", {}).get("hits", [])


def _search_with_age_range(viewer, cities: list[str], max_delta: int = 3) -> list[dict] | None:
    base_min = max(0, viewer.age - 2)
    base_max = viewer.age + 2
    for delta in range(0, max_delta + 1):
        min_age = max(0, base_min - delta)
        max_age = base_max + delta
        try:
            hits = _fetch_candidates(viewer, min_age, max_age, cities)
        except Exception:
            return None
        if hits:
            return hits
    return []


def _db_fallback(viewer_id: int, viewer, blocked: set[int]) -> Optional[UsersTable]:
    """Холодный старт: показываем любые активные анкеты из PostgreSQL, если ES пуст/недоступен."""
    users = Store.user.list(
        is_approved=True,
        is_enabled=True,
        moderation_status="approved",
        limit=1000,
    )
    candidates = [
        user for user in users
        if user.user_id != viewer_id
        and (user.age or 0) >= 18
        and user.user_id not in blocked
    ]
    if not candidates:
        return None

    # В холодном старте всё равно уважаем выбор пола, если такие анкеты есть
    preference = getattr(viewer, "find_sex", None)
    if preference in ("male", "female"):
        wanted = preference == "male"
        preferred = [user for user in candidates if bool(user.sex) == wanted]
        if preferred:
            candidates = preferred

    ids = [user.user_id for user in candidates]
    swiped = Store.swipe.swiped_versions(viewer_id, ids)
    viewed = Store.view.viewed_from(viewer_id, ids)

    for candidate in candidates:
        if candidate.user_id in viewed:
            continue
        if (candidate.consent_version or 1) in swiped.get(candidate.user_id, set()):
            continue
        return candidate
    return None


def find_next_profile(viewer_id: int) -> Optional[UsersTable]:
    viewer = Store.user.get_by_user_id(viewer_id)
    if not viewer or viewer.moderation_status == "rejected":
        return None

    try:
        ensure_index()
    except Exception:
        pass  # ES недоступен — ниже сработает fallback на PostgreSQL

    blocked = Store.block.related_ids(viewer_id)
    try:
        hits: list[dict] | None = _search_with_age_range(
            viewer, [viewer.city], max_delta=3
        )
    except Exception:
        hits = None
    if hits is None:
        hits = []

    if not hits:
        nearest_cities = get_nearest_cities(viewer.city, limit=5)
        for city in nearest_cities:
            try:
                hits = _search_with_age_range(viewer, [city], max_delta=3)
            except Exception:
                hits = None
            if hits is None:
                hits = []
            if hits:
                break

    # Проверяем в БД только пришедших из ES кандидатов, а не всю историю свайпов/просмотров
    candidate_ids = [
        int(hit.get("_source", {}).get("user_id", 0))
        for hit in hits
    ]
    candidate_ids = [user_id for user_id in candidate_ids if user_id]
    candidates = Store.user.get_by_user_ids(candidate_ids)
    swiped = Store.swipe.swiped_versions(viewer_id, candidate_ids)
    viewed = Store.view.viewed_from(viewer_id, candidate_ids)

    # Лучшие кандидаты первыми; небольшой разброс не даёт всегда брать минимальный ID
    hits.sort(
        key=lambda h: _candidate_score(viewer, h.get("_source", {}))
        + (int(h.get("_source", {}).get("user_id", 0)) % 7) / 10.0,
        reverse=True,
    )

    for hit in hits:
        source = hit.get("_source", {})
        candidate_user_id = int(source.get("user_id", 0))

        if candidate_user_id in viewed or candidate_user_id in blocked:
            continue

        candidate = candidates.get(candidate_user_id)
        if not candidate:
            continue
        if (
            not candidate.is_approved
            or not candidate.is_enabled
            or candidate.moderation_status != "approved"
            or (candidate.age or 0) < 18
        ):
            continue
        if (candidate.consent_version or 1) in swiped.get(candidate.user_id, set()):
            continue
        return candidate

    return _db_fallback(viewer_id, viewer, blocked)
