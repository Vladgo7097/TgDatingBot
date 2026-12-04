import asyncio
import re
import time
from math import radians, sin, cos, asin, sqrt

import aiohttp

from config import NOMINATIM_USER_AGENT
from store import Store

_LOCK = asyncio.Lock()
_LAST_REQUEST_AT = 0.0
_MIN_INTERVAL_SEC = 1.0
_NEAREST_CACHE: dict[tuple[str, int], tuple[float, list[str]]] = {}
_NEAREST_TTL_SEC = 600

# GeoNames feature codes for real populated places only: cities, towns,
# villages, urban-type settlements and other inhabited localities.
# Everything else (regions, districts, POIs, abandoned/historical places,
# parts of cities such as neighbourhoods) must be rejected.
_SETTLEMENT_FEATURE_CODES = {
    "PPLC",   # capital
    "PPLA",   # seat of first-order administrative division
    "PPLA2",  # seat of second-order administrative division
    "PPLA3",  # seat of third-order administrative division
    "PPLA4",  # seat of fourth-order administrative division
    "PPLG",   # seat of government
    "PPL",    # populated place
    "PPLL",   # populated locality
    "PPLF",   # farm village
}


def _norm_city(value: str) -> str:
    value = value.lower().strip().replace("ё", "е")
    value = re.sub(r"[^a-z0-9а-я]+", " ", value, flags=re.IGNORECASE)
    value = re.sub(r"\s+", " ", value).strip()
    return value


def normalize_city_key(value: str) -> str:
    if not value:
        return ""
    return _norm_city(value)


async def resolve_city(city: str) -> str | None:
    """Return a real, geocoded settlement name or None for arbitrary words."""
    if not city:
        return None
    norm = _norm_city(city)
    if not norm:
        return None

    # Only previously geocoded places get cached, so a cache hit is safe.
    cached = Store.city.get_by_norm(norm) or Store.city.get_by_name(city.strip())
    if cached:
        return cached.name

    result = await _fetch_nominatim(city)
    if not result:
        return None

    name, lat, lon = result
    Store.city.upsert(norm=norm, name=name, lat=lat, lon=lon)
    _NEAREST_CACHE.clear()
    return name


def get_nearest_cities(city: str, limit: int = 5) -> list[str]:
    if not city:
        return []
    norm = _norm_city(city)
    cache_key = (norm, limit)
    cached = _NEAREST_CACHE.get(cache_key)
    if cached and time.monotonic() - cached[0] < _NEAREST_TTL_SEC:
        return cached[1]

    base = Store.city.get_by_norm(norm) or Store.city.get_by_name(city.strip())
    if not base:
        return []

    base_lat = float(base.lat)
    base_lon = float(base.lon)

    all_cities = Store.city.list(limit=10000)
    results: list[tuple[float, str]] = []
    for item in all_cities:
        if item.id == base.id or item.lat is None or item.lon is None:
            continue
        try:
            dist = _haversine_km(base_lat, base_lon, float(item.lat), float(item.lon))
        except (TypeError, ValueError):
            continue
        results.append((dist, item.name))
    results.sort(key=lambda item: item[0])
    nearest = [name for _, name in results[:limit]]
    _NEAREST_CACHE[cache_key] = (time.monotonic(), nearest)
    return nearest


def _parse_geocoding(data, fallback: str) -> tuple[str, float, float] | None:
    """Разбор ответа Open-Meteo Geocoding API."""
    if not isinstance(data, dict):
        return None
    results = data.get("results") or []
    if not results or not isinstance(results[0], dict):
        return None
    item = results[0]

    # Open-Meteo uses GeoNames feature codes. Accept only inhabited places:
    # cities, towns, villages and urban-type settlements. Regions, districts,
    # neighbourhoods, POIs and abandoned/historical places are not locations.
    feature_code = str(item.get("feature_code") or "").upper()
    if feature_code not in _SETTLEMENT_FEATURE_CODES:
        return None

    name = str(item.get("name") or "").strip()
    if not name:
        return None

    try:
        lat = float(item["latitude"])
        lon = float(item["longitude"])
    except (KeyError, TypeError, ValueError):
        return None
    return name, lat, lon


async def _geocode_once(query: str):
    global _LAST_REQUEST_AT
    params = {
        "name": query,
        "count": 1,
        "language": "ru",
        "format": "json",
    }
    async with _LOCK:
        now = time.monotonic()
        wait_for = _MIN_INTERVAL_SEC - (now - _LAST_REQUEST_AT)
        if wait_for > 0:
            await asyncio.sleep(wait_for)
        async with aiohttp.ClientSession(
            timeout=aiohttp.ClientTimeout(total=8)
        ) as session:
            async with session.get(
                "https://geocoding-api.open-meteo.com/v1/search", params=params
            ) as resp:
                if resp.status != 200:
                    return None
                data = await resp.json()
        _LAST_REQUEST_AT = time.monotonic()
    return data


async def _fetch_nominatim(query: str) -> tuple[str, float, float] | None:
    """Геокодинг названия города.

    Nominatim для этого IP отдаёт 403, поэтому города вручную никогда не получали
    координаты и не попадали в поиск соседних городов. Open-Meteo отдаёт корректные
    координаты по русским названиям без ключа.
    """
    queries = [query]
    cleaned = re.sub(r"['’`]", "", query).strip()
    if cleaned and cleaned != query:
        queries.append(cleaned)
    for name in queries:
        result = _parse_geocoding(await _geocode_once(name), name)
        if result:
            return result
    return None


def _parse_reverse(data) -> str | None:
    """Extract a settlement name from Photon reverse-geocoding response."""
    if not isinstance(data, dict):
        return None
    features = data.get("features") or []
    if not features or not isinstance(features[0], dict):
        return None
    props = features[0].get("properties") or {}
    # Only settlement fields. Never fall back to district/state/name — that
    # would turn an arbitrary POI or administrative area into a "city".
    name = (
        props.get("city")
        or props.get("town")
        or props.get("village")
        or props.get("hamlet")
        or props.get("locality")
    )
    return name or None


async def resolve_city_from_coords(lat: float, lon: float) -> str | None:
    """Reverse-geocoding координат через Nominatim, результат кэшируем в БД."""
    global _LAST_REQUEST_AT
    params = {"lat": lat, "lon": lon, "limit": 1}
    headers = {"User-Agent": NOMINATIM_USER_AGENT}

    async with _LOCK:
        now = time.monotonic()
        wait_for = _MIN_INTERVAL_SEC - (now - _LAST_REQUEST_AT)
        if wait_for > 0:
            await asyncio.sleep(wait_for)
        async with aiohttp.ClientSession(
            timeout=aiohttp.ClientTimeout(total=8)
        ) as session:
            async with session.get(
                "https://photon.komoot.io/reverse",
                params=params,
                headers=headers,
            ) as resp:
                if resp.status != 200:
                    return None
                data = await resp.json()
        _LAST_REQUEST_AT = time.monotonic()

    name = _parse_reverse(data)
    if not name:
        return None

    norm = _norm_city(name)
    if norm:
        Store.city.upsert(norm=norm, name=name, lat=lat, lon=lon)
        _NEAREST_CACHE.clear()
    return name


async def city_from_location(lat: float, lon: float) -> str | None:
    """Город по координатам: сначала своя БД, потом reverse-geocoding."""
    best: tuple[float, str] | None = None
    for city in Store.city.list(limit=10000):
        if city.lat is None or city.lon is None:
            continue
        distance = _haversine_km(lat, lon, float(city.lat), float(city.lon))
        if best is None or distance < best[0]:
            best = (distance, city.name)
    if best and best[0] <= 50:
        return best[1]
    return await resolve_city_from_coords(lat, lon)


def _haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371.0
    dlat = radians(lat2 - lat1)
    dlon = radians(lon2 - lon1)
    a = sin(dlat / 2) ** 2 + cos(radians(lat1)) * cos(radians(lat2)) * sin(dlon / 2) ** 2
    return 2 * r * asin(sqrt(a))
