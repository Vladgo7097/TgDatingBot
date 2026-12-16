import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.base import StorageKey
from aiogram.fsm.storage.memory import MemoryStorage
from sqlalchemy import insert, select, text

from store import Store
from store.models import CityTable, UsersTable
from store.repositories import CityRepository, UsersRepository
from telegram.user.handlers import profile
from telegram.user.keyboards.profile import city_keyboard
from telegram.user.states.profile import ProfileStates
from utilits import city
from utilits.dt import utc_now


@pytest.fixture
def db(monkeypatch):
    with Store.engine.connect() as conn:
        for name in ('Cities', 'Users', 'Media', 'Outbox'):
            conn.execute(text(f'CREATE TEMP TABLE "{name}" (LIKE public."{name}" INCLUDING ALL) ON COMMIT DROP'))
            conn.execute(text(f'CREATE TEMP SEQUENCE seq_{name}'))
            conn.execute(text(f'''ALTER TABLE pg_temp."{name}" ALTER COLUMN id SET DEFAULT nextval('seq_{name}')'''))
        monkeypatch.setattr(Store._get(), 'city', CityRepository(conn))
        monkeypatch.setattr(Store._get(), 'user', UsersRepository(conn))
        monkeypatch.setattr(Store._get(), 'engine', conn)
        monkeypatch.setattr(Store.media, 'list', lambda **kwargs: [])
        yield conn
        conn.rollback()


def photon(name='Brovary', **fields):
    props = dict(type='city', osm_value='city', osm_type='R', osm_id=1929810,
                 name=name, state='Kyiv Oblast', country='Ukraine', countrycode='UA')
    return {'features': [{'properties': props | fields,
                          'geometry': {'type': 'Point', 'coordinates': [30.79005, 50.51112]}}]}


def geonames(**fields):
    return dict(id=711390, name='Бровары', country='Украина', country_code='UA',
                admin1='Киевская область', feature_code='PPLA2', latitude=50.51097, longitude=30.79106) | fields


def test_city_keyboard_has_only_geo_button():
    keyboard = city_keyboard()
    assert len(keyboard.keyboard) == 1
    button = keyboard.keyboard[0][0]
    assert button.request_location is True
    assert button.icon_custom_emoji_id == '5215201190635153634'


def test_only_valid_settlement_centers():
    invalid = [geonames(feature_code=code) for code in ('ADM1', 'ADM2', 'PPLX', 'PPLQ', 'PPLH', 'POI', None)]
    invalid.extend([None, geonames(latitude='NaN'), geonames(longitude=181), geonames(id=None)])
    assert city._parse_geocoding({'results': invalid}) == []
    for data in [photon(type='house', city='Киев'), photon(osm_value='municipality'),
                 photon(osm_value='square'), {'features': [None, {'properties': []}]}]:
        assert not list(city._photon_places(data))


@pytest.mark.parametrize('wrong', [dict(country_code='PL'), dict(latitude=48.96, longitude=25.45)])
def test_reverse_rejects_distant_or_foreign_namesake(monkeypatch, wrong):
    request = AsyncMock(side_effect=[photon(), {'results': [geonames(**wrong)]}])
    monkeypatch.setattr(city, '_request', request)
    place = asyncio.run(city.city_from_location(50.51432, 30.80543))
    assert (place.name, place.lat, place.lon) == ('Brovary', 50.51112, 30.79005)


def test_outage_uses_only_near_verified_center(db, monkeypatch):
    monkeypatch.setattr(city, '_MIN_INTERVAL_SEC', 0)
    monkeypatch.setattr(city.aiohttp, 'ClientSession', Mock(side_effect=TimeoutError))
    Store.city.upsert('legacy', 'Частная точка', 50.514, 30.805)
    Store.city.upsert('geonames:703448', 'Киев', 50.45, 30.52, 'Украина')
    assert asyncio.run(city.city_from_location(50.514, 30.805)) is None
    Store.city.upsert('geonames:711390', 'Бровары', 50.51097, 30.79106, 'Украина')
    assert asyncio.run(city.city_from_location(50.514, 30.805)).name == 'Бровары'
    assert asyncio.run(city.resolve_city('Бровары'))[0].name == 'Бровары'
    assert asyncio.run(city.resolve_city('абракадабра')) == []


def test_manual_city_matches_local_spelling_and_region(monkeypatch):
    namesake = geonames(id=711391, name='Бровари', admin1='Тернопольская область', latitude=48.96, longitude=25.45)
    responses = [{'results': [namesake]}, {'results': [geonames(name='Бровари', admin1='Київська область')]}]
    monkeypatch.setattr(city, '_request', AsyncMock(side_effect=responses * 2))
    options = asyncio.run(city.resolve_city('Бровари'))
    assert len(options) == 2 and options[0].label != options[1].label
    assert asyncio.run(city.resolve_city('Бровари, Київська')) == [options[1]]
    assert options[1].norm == 'geonames:711390'


def message():
    return SimpleNamespace(from_user=SimpleNamespace(id=42), text=None, answer=AsyncMock(),
                           bot=AsyncMock(), location=SimpleNamespace(latitude=50.51432, longitude=30.80543))


def callback(msg, data):
    return SimpleNamespace(message=msg, from_user=msg.from_user, data=data, answer=AsyncMock())


def test_confirmation_rejects_stale_buttons_and_persists_centre_only(db, monkeypatch):
    request = AsyncMock(side_effect=[photon(), {'results': [geonames()]}] * 2)
    monkeypatch.setattr(city, '_request', request)
    Store.city.upsert('geonames:703448', 'Киев', 50.45, 30.52, 'Украина')

    async def scenario():
        state = FSMContext(MemoryStorage(), StorageKey(bot_id=1, chat_id=42, user_id=42))
        await state.set_state(ProfileStates.waiting_city)
        msg = message()
        await profile.st_profile_states(msg, state)
        assert request.await_args_list[0].kwargs['lat'] == 50.514
        assert 'Бровары, Киевская область, Украина' in msg.answer.await_args.args[0]
        pending = await state.get_data()
        assert 'city' not in pending and '50.51432' not in json.dumps(pending)
        buttons = msg.answer.await_args.kwargs['reply_markup'].inline_keyboard
        stale = callback(msg, buttons[0][0].callback_data)
        await profile.cb_confirm_city(callback(msg, buttons[1][0].callback_data), state)
        assert await state.get_state() == ProfileStates.waiting_city.state
        await profile.st_profile_states(msg, state)
        await profile.cb_confirm_city(stale, state)
        assert 'city' not in await state.get_data()
        assert Store.city.count() == 1
        confirm = msg.answer.await_args.kwargs['reply_markup'].inline_keyboard[0][0]
        await profile.cb_confirm_city(callback(msg, confirm.callback_data), state)
        assert await state.get_state() == ProfileStates.waiting_about.state
        data = await state.get_data()
        assert data['city'] == 'Бровары'
        center = Store.city.get(data['city_id'])
        assert (center.lat, center.lon) == (50.51097, 30.79106)
        assert not data['city_options']
        msg.bot.send_photo.assert_awaited_once()

    asyncio.run(scenario())


def test_edit_location_and_manual_correction(db, monkeypatch):
    db.execute(insert(UsersTable).values(user_id=42, name='Test', age=30, sex=True, city='Киев',
                                         text='', expire_subscription_date=utc_now()))
    monkeypatch.setattr(profile, '_finalize_profile_edit', AsyncMock())
    monkeypatch.setattr(city, '_request', AsyncMock(side_effect=[photon(), {'results': [geonames()]},
        {'results': [geonames(id=2, name='Буча', longitude=30.209), geonames(id=3, name='Буча',
         admin1='Другая область', longitude=24)]}, {}]))

    async def scenario():
        msg = message()
        state = FSMContext(MemoryStorage(), StorageKey(bot_id=1, chat_id=42, user_id=42))
        await profile.cb_profile_edit_menu(callback(msg, 'user:profile_edit:city'), state)
        assert msg.answer.await_args.kwargs['reply_markup'].keyboard[0][0].request_location
        await profile.st_profile_states(msg, state)
        assert 'Бровары' in msg.answer.await_args.args[0]
        assert Store.user.get_by_user_id(42).city == 'Киев'
        msg.location, msg.text = None, 'Буча'
        await profile.st_profile_states(msg, state)
        options = msg.answer.await_args.kwargs['reply_markup'].inline_keyboard
        assert len(options) == 3
        await profile.cb_confirm_city(callback(msg, options[0][0].callback_data), state)
        user = Store.user.get_by_user_id(42)
        assert user.city == 'Буча' and Store.city.get(user.city_id).lon == 30.209
        assert user.consent_version == 2
        profile._finalize_profile_edit.assert_awaited_once()

    asyncio.run(scenario())


def test_legacy_lookup_never_sends_old_coordinates(db, monkeypatch):
    db.execute(insert(UsersTable).values(user_id=42, name='Test', age=30, sex=True, city='Бровары',
                                         text='', expire_subscription_date=utc_now()))
    Store.city.upsert('legacy', 'Бровары', 50.51432, 30.80543)
    request = AsyncMock(return_value={'results': [geonames()]})
    monkeypatch.setattr(city, '_request', request)
    asyncio.run(city.refresh_legacy_centers())
    assert request.await_args.kwargs['name'] == 'Бровары'
    assert 'lat' not in request.await_args.kwargs and 'lon' not in request.await_args.kwargs
    assert db.scalar(select(CityTable.lat).where(CityTable.country.is_not(None))) == 50.51097
    assert Store.city.missing_centers() == []
