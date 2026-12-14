"""Resolve settlements without persisting a Telegram location or a POI."""
import asyncio
import re
import time
from dataclasses import asdict, dataclass
from math import radians, sin, cos, asin, sqrt

import aiohttp

from config import NOMINATIM_USER_AGENT
from store import Store

_LOCK = asyncio.Lock()
_LAST_REQUEST_AT = 0.0
_MIN_INTERVAL_SEC = 1.0
_SETTLEMENT_FEATURE_CODES = {
    'PPLC', 'PPLA', 'PPLA2', 'PPLA3', 'PPLA4', 'PPLG', 'PPL', 'PPLL', 'PPLF',
}


@dataclass(frozen=True)
class Settlement:
    norm: str
    name: str
    country: str
    region: str | None
    lat: float
    lon: float

    @property
    def label(self) -> str:
        return ', '.join(dict.fromkeys(x for x in (self.name, self.region, self.country) if x))


def normalize_city_key(value: str) -> str:
    return re.sub(r'[\W_]+', ' ', (value or '').casefold().replace('ё', 'е')).strip()


def _haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    dlat, dlon = radians(lat2 - lat1), radians(lon2 - lon1)
    a = sin(dlat / 2) ** 2 + cos(radians(lat1)) * cos(radians(lat2)) * sin(dlon / 2) ** 2
    return 12742 * asin(sqrt(min(1, a)))


async def _request(url: str, **params) -> dict:
    global _LAST_REQUEST_AT
    try:
        async with asyncio.timeout(7):
            async with _LOCK:
                delay = _MIN_INTERVAL_SEC - (time.monotonic() - _LAST_REQUEST_AT)
                if delay > 0:
                    await asyncio.sleep(delay)
                _LAST_REQUEST_AT = time.monotonic()
            async with aiohttp.ClientSession(headers={'User-Agent': NOMINATIM_USER_AGENT}) as session:
                async with session.get(url, params=params) as response:
                    if response.status == 200:
                        data = await response.json()
                        if isinstance(data, dict):
                            return data
    except (aiohttp.ClientError, TimeoutError, ValueError, OSError):
        # Client errors can contain the full request URL, including the location.
        pass
    return {}


def _text(value) -> str:
    return ' '.join(value.split()) if isinstance(value, str) else ''


def _settlement(key, name, country, region, lat, lon) -> Settlement | None:
    name, country = _text(name), _text(country)
    if not name or not country:
        return None
    try:
        lat, lon = float(lat), float(lon)
    except (ValueError, TypeError, OverflowError):
        return None
    if -90 <= lat <= 90 and -180 <= lon <= 180:
        return Settlement(key, name, country, _text(region) or None, lat, lon)
    return None


def _parse_geocoding(data: dict, code: str = '') -> list[Settlement]:
    results = data.get('results')
    places = []
    for item in results if isinstance(results, list) else []:
        if not isinstance(item, dict) or _text(item.get('feature_code')) not in _SETTLEMENT_FEATURE_CODES:
            continue
        if code and item.get('country_code') != code:
            continue
        if not isinstance(item.get('id'), int):
            continue
        place = _settlement(f"geonames:{item['id']}", item.get('name'), item.get('country'),
                            item.get('admin1'), item.get('latitude'), item.get('longitude'))
        if place:
            places.append(place)
    return places


async def _geocode(query: str, code: str = '', *, language: str = 'ru') -> list[Settlement]:
    params = dict(name=query, count=20, language=language, format='json')
    if code:
        params['countryCode'] = code
    data = await _request('https://geocoding-api.open-meteo.com/v1/search', **params)
    return _parse_geocoding(data, code)


def _photon_places(data: dict):
    # Only settlement geometries qualify. A house can also have a 'city' property.
    features = data.get('features')
    for feature in features if isinstance(features, list) else []:
        if not isinstance(feature, dict):
            continue
        props, geometry = feature.get('properties'), feature.get('geometry')
        if not isinstance(props, dict) or not isinstance(geometry, dict):
            continue
        if props.get('type') != 'city' or props.get('osm_value') not in ('city', 'town', 'village', 'hamlet'):
            continue
        point = geometry.get('coordinates')
        if geometry.get('type') != 'Point' or not isinstance(point, list) or len(point) != 2:
            continue
        if props.get('osm_type') not in ('R', 'N', 'W') or not isinstance(props.get('osm_id'), int):
            continue
        place = _settlement(f"osm:{props['osm_type']}{props['osm_id']}", props.get('name'),
                            props.get('country'), props.get('state'), point[1], point[0])
        if place:
            yield place, _text(props.get('countrycode')).upper()


def _cached(name: str | None = None) -> list[Settlement]:
    return [Settlement(c.norm, c.name, c.country, c.region, c.lat, c.lon)
            for c in Store.city.verified_centers(name)]


async def city_from_location(lat: float, lon: float) -> Settlement | None:
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        return None
    data = await _request('https://photon.komoot.io/reverse', lat=round(lat, 3), lon=round(lon, 3),
                          layer='city', lang='en', limit=10, radius=20)
    for place, code in _photon_places(data):
        if _haversine_km(lat, lon, place.lat, place.lon) > 20:
            continue
        # Match the Russian display name and ID used for typed cities only if
        # both services agree on the country and the settlement center.
        if code:
            options = await _geocode(place.name, code)
            def distance(other):
                return _haversine_km(place.lat, place.lon, other.lat, other.lon)

            nearest = min(options, key=distance, default=None)
            if nearest and distance(nearest) <= 3:
                return nearest
        return place

    def distance_to_user(place):
        return _haversine_km(lat, lon, place.lat, place.lon)

    nearest = min(_cached(), key=distance_to_user, default=None)
    return nearest if nearest and distance_to_user(nearest) <= 3 else None


async def resolve_city(query: str) -> list[Settlement]:
    """Allow a region or country after a comma to narrow down namesakes."""
    name, *hints = [part.strip() for part in query.split(',')]
    if not normalize_city_key(name) or len(query) > 160:
        return []
    # Open-Meteo changes the search index as well as the display language.
    # Both spellings share a GeoNames ID, even when the labels differ.
    places = await _geocode(name)
    if re.search('[а-яіїєґ]', name, re.I):
        places.extend(await _geocode(name, language='uk'))
    cleaned = re.sub(r"['’`]", '', name).strip()
    if not places and cleaned and cleaned != name:
        places = await _geocode(cleaned)
    if not places:
        data = await _request('https://photon.komoot.io/api', q=name, layer='city', limit=10)
        places = [p for p, _ in _photon_places(data) if normalize_city_key(p.name) == normalize_city_key(name)]
    if not places:
        places = _cached(name)
    matches = [p for p in places if all(normalize_city_key(h) in normalize_city_key(p.label) for h in hints)]
    exact = [p for p in matches if normalize_city_key(p.name) == normalize_city_key(name)]
    unique = {}
    for place in exact or matches:
        unique.setdefault(place.norm, place)
    return list(unique.values())[:6]


async def refresh_legacy_centers() -> None:
    """Look up missing centers by public name only. Never edit existing profiles."""
    for name, lat, lon in await asyncio.to_thread(Store.city.missing_centers):
        candidates = [p for p in await resolve_city(name)
                      if normalize_city_key(p.name) == normalize_city_key(name)
                      and _haversine_km(lat, lon, p.lat, p.lon) <= 25]
        if len(candidates) == 1:
            await asyncio.to_thread(Store.city.upsert, **asdict(candidates[0]))
