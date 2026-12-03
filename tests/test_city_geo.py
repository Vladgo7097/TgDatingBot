import asyncio
from types import SimpleNamespace

from store import Store
from telegram.user.handlers.profile import _resolve_city_from_update
from telegram.user.keyboards.profile import city_keyboard
import utilits.city as city_module
from utilits.city import city_from_location, normalize_city_key


def test_city_keyboard_has_only_geo_button():
    keyboard = city_keyboard()
    assert len(keyboard.keyboard) == 1
    button = keyboard.keyboard[0][0]
    assert button.request_location is True
    assert button.icon_custom_emoji_id == "5215201190635153634"


def test_city_from_location_finds_nearest():
    city_id = Store.city.upsert(
        norm="testgeocity", name="Тестгород", lat=50.0, lon=30.0
    )
    try:
        assert asyncio.run(city_from_location(50.01, 30.01)) == "Тестгород"
    finally:
        Store.city.delete(city_id)


def test_city_from_location_uses_reverse_when_db_empty(monkeypatch):
    async def fake_reverse(lat, lon):
        return "ГородИзКоординат"

    monkeypatch.setattr(city_module, "resolve_city_from_coords", fake_reverse)
    assert asyncio.run(city_from_location(10.0, 20.0)) == "ГородИзКоординат"


def test_parse_geocoding_response():
    data = {"results": [{"name": "Киев", "latitude": 50.45, "longitude": 30.52}]}
    assert city_module._parse_geocoding(data, "Киев") == ("Киев", 50.45, 30.52)
    assert city_module._parse_geocoding({"results": []}, "Киев") is None


def test_resolve_city_persists_coordinates(monkeypatch):
    async def fake_fetch(query):
        return ("КоординатныйГород", 11.0, 22.0)

    monkeypatch.setattr(city_module, "_fetch_nominatim", fake_fetch)
    city_id = None
    try:
        name = asyncio.run(city_module.resolve_city("КоординатныйГород"))
        city = Store.city.get_by_norm(normalize_city_key("КоординатныйГород"))
        assert name == "КоординатныйГород"
        assert city is not None and city.lat == 11.0 and city.lon == 22.0
        city_id = city.id
    finally:
        if city_id:
            Store.city.delete(city_id)


def test_resolve_city_from_location_message():
    city_id = Store.city.upsert(
        norm="testgeocity2", name="Геопород", lat=55.0, lon=37.0
    )
    try:
        update = SimpleNamespace(
            location=SimpleNamespace(latitude=55.0, longitude=37.0),
            text=None,
        )
        assert asyncio.run(_resolve_city_from_update(update)) == "Геопород"
    finally:
        Store.city.delete(city_id)
