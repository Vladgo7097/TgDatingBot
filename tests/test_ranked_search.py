import asyncio
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import insert, text, update

from store import Store
from store.elastic.matcher import find_next_profile, reserve_next_profile
from store.models import (
    AnalyticsEvent, BlockTable, CityTable, DailyActivity, MatchTable, PersistentBlockTable,
    SwipeTable, UsersTable, ViewTable,
)
from store.repositories import UsersRepository
from telegram.user.handlers import search
from telegram.user.handlers.profile import _update_profile
from telegram.user.keyboards.search import search_keyboard
from telegram.utilits.matching import register_swipe
from utilits.dt import utc_now


@pytest.fixture
def db(monkeypatch):
    # Temporary tables keep real test-bot accounts out of the ranking and vice versa.
    with Store.engine.connect() as conn:
        conn.execute(text('CREATE TEMP SEQUENCE search_test_ids'))
        for model in (UsersTable, CityTable, ViewTable, SwipeTable, MatchTable, DailyActivity,
                      BlockTable, PersistentBlockTable, AnalyticsEvent):
            name = model.__tablename__
            conn.execute(text(f'CREATE TEMP TABLE "{name}" (LIKE public."{name}" INCLUDING ALL) ON COMMIT DROP'))
            conn.execute(text(f'''ALTER TABLE pg_temp."{name}" ALTER COLUMN id
                                  SET DEFAULT nextval('pg_temp.search_test_ids')'''))
        monkeypatch.setattr(Store._get(), 'engine', conn)
        monkeypatch.setattr(Store._get(), 'user', UsersRepository(conn))
        monkeypatch.setattr(Store.block, 'engine', conn)
        monkeypatch.setattr(Store.view, 'engine', conn)
        monkeypatch.setattr(Store.media, 'list', lambda **kwargs: [])
        monkeypatch.setattr('telegram.utilits.matching.track', lambda *a, **kw: None)
        conn.execute(insert(UsersTable), profile(1, sex=True, find_sex='female', text='театр музыка'))
        yield conn
        conn.rollback()


def profile(uid, **kw):
    return dict(user_id=uid, name='Demo', age=30, sex=False, find_sex='male', city='Киев',
                text='', is_approved=True, is_enabled=True, moderation_status='approved',
                created_at=utc_now() - timedelta(days=60), expire_subscription_date=utc_now()) | kw


def viewed(db, uid, days, version=1):
    db.execute(insert(ViewTable).values(user_id=1, target_user_id=uid, impression_id=f'old{uid}',
                                      created_at=utc_now() - timedelta(days=days), target_consent_version=version))


def swipe(db, uid, days, action=0, incoming=False):
    db.execute(insert(SwipeTable).values(user_id=uid if incoming else 1, target_user_id=1 if incoming else uid,
                                        target_version=1, target_consent_version=1, action=action,
                                        created_at=utc_now() - timedelta(days=days)))


def test_search_reaches_last_of_1001_profiles(db):
    db.execute(insert(UsersTable), [profile(uid) for uid in range(2, 1002)])
    db.execute(insert(ViewTable), [dict(user_id=1, target_user_id=i, impression_id=str(i),
                                        target_consent_version=1) for i in range(2, 1001)])
    assert find_next_profile(1).user_id == 1001


def test_exhaust_tiers_before_widening(db):
    for name, km in [('Киев', 0), ('Near', 12), ('Next', 35), ('Mid', 80), ('Far', 150), ('Away', 210)]:
        db.execute(insert(CityTable).values(name=name, norm=name.lower(), country='Украина', lat=km / 111.2, lon=30))
    for uid, city, age in [(2, 'Away', 30), (3, 'Far', 40), (4, 'Mid', 37), (5, 'Next', 30),
                           (6, 'Near', 35), (7, 'Киев', 34), (8, 'Киев', 32)]:
        db.execute(insert(UsersTable), profile(uid, city=city, age=age))
    for uid in (8, 7, 6, 5, 4, 3):
        candidate, impression = reserve_next_profile(1, None, None, expanded=False)
        assert candidate.user_id == uid and impression
    assert find_next_profile(1) is None
    assert find_next_profile(1, expanded=True).user_id == 2


def test_namesakes_are_not_local_and_legacy_points_do_not_set_distance(db):
    for i, lat, region in [(101, 50, 'North'), (102, 40, 'South')]:
        db.execute(insert(CityTable).values(id=i, name='Same', norm=str(i), lat=lat, lon=30,
                                           country='Ukraine', region=region))
    db.execute(update(UsersTable).values(city='Same', city_id=101))
    db.execute(insert(UsersTable), profile(2, city='Same', city_id=102))
    db.execute(insert(CityTable).values(name='Near', norm='legacy', lat=50.01, lon=30))
    db.execute(insert(UsersTable), profile(3, city='Near'))
    assert find_next_profile(1) is None
    db.execute(insert(CityTable).values(name='Near', norm='verified', lat=50.1, lon=30, country='Ukraine'))
    assert find_next_profile(1).user_id == 3
    db.execute(insert(UsersTable), profile(4, city='Другое написание', city_id=101))
    assert find_next_profile(1).user_id == 4


@pytest.mark.parametrize('fields', [dict(sex=True, find_sex='any'), dict(find_sex='female'),
                                    dict(age=17), dict(is_enabled=False), dict(is_approved=False),
                                    dict(moderation_status='pending')])
def test_wide_search_obeys_preferences_and_eligibility(db, fields):
    db.execute(insert(UsersTable), profile(2, **fields))
    assert find_next_profile(1, expanded=True) is None


def test_any_and_legacy_preferences(db):
    db.execute(update(UsersTable).values(find_sex='any'))
    db.execute(insert(UsersTable), profile(2, sex=True, find_sex=None))
    assert find_next_profile(1) is None
    db.execute(update(UsersTable).where(UsersTable.user_id == 2).values(find_sex='male'))
    assert find_next_profile(1).user_id == 2
    db.execute(update(UsersTable).where(UsersTable.user_id == 1).values(find_sex=None))
    assert find_next_profile(1, expanded=True) is None


def test_exclude_blocks_matches_and_unanswered_likes(db):
    db.execute(insert(UsersTable), [profile(i) for i in range(2, 6)])
    db.execute(insert(BlockTable).values(user_id=1, blocked_user_id=2))
    db.execute(insert(PersistentBlockTable).values(user_id=3, blocked_user_id=1))
    db.execute(insert(MatchTable).values(first_user_id=1, second_user_id=4, first_version=1, second_version=1))
    swipe(db, 5, 365, action=1)
    assert find_next_profile(1, expanded=True) is None


def test_activity_interests_incoming_like_and_new_profile(db):
    db.execute(insert(UsersTable), [profile(2), profile(3, created_at=utc_now())])
    assert find_next_profile(1).user_id == 3
    db.execute(update(UsersTable).where(UsersTable.user_id == 2).values(text='Увлечения и хобби: Музыка, театр'))
    assert find_next_profile(1).user_id == 2
    swipe(db, 3, 1, action=1, incoming=True)
    assert find_next_profile(1).user_id == 3
    now = utc_now()
    db.execute(insert(DailyActivity).values(user_id=2, last_activity=now, day=now.date()))
    assert find_next_profile(1).user_id == 2


def test_view_cooldown_and_significant_edit(db):
    db.execute(insert(UsersTable), [profile(2), profile(3)])
    viewed(db, 2, 6)
    viewed(db, 3, 7)
    assert find_next_profile(1).user_id == 3
    _, impression = reserve_next_profile(1, None, None, expanded=False)
    _update_profile(2, name='Rename')
    assert find_next_profile(1) is None
    _update_profile(3, text='Updated')
    assert register_swipe(1, 3, 2, 1, impression, 2) == (False, False, None)
    assert find_next_profile(1).user_id == 3


def test_skip_expires_and_new_impression_can_match_once(db):
    db.execute(insert(UsersTable), profile(2))
    swipe(db, 2, 29)
    swipe(db, 2, 1, action=1, incoming=True)
    assert find_next_profile(1, expanded=True) is None
    db.execute(update(SwipeTable).where(SwipeTable.user_id == 1).values(created_at=utc_now() - timedelta(days=30)))
    candidate, impression = reserve_next_profile(1, None, None, expanded=False)
    assert candidate.user_id == 2
    assert register_swipe(1, 2, 1, 1, impression, 1)[:2] == (True, True)
    assert register_swipe(1, 2, 1, 0, impression, 1) == (False, False, None)
    assert find_next_profile(1, expanded=True) is None
    assert db.scalar(text('SELECT count(*) FROM "Matches"')) == 1


def test_quota_and_wide_button_length(db):
    db.execute(insert(UsersTable), [profile(2, age=54), profile(3, city='Unknown')])
    since = utc_now() - timedelta(hours=1)
    assert reserve_next_profile(1, 1, since, expanded=False) == (None, None)
    _, impression = reserve_next_profile(1, 1, since, expanded=True)
    keyboard = search_keyboard(4503599627370495, impression, expanded=True)
    for button in keyboard.inline_keyboard[0]:
        assert button.callback_data.endswith(':wide') and len(button.callback_data.encode()) <= 64
    candidate, denied = reserve_next_profile(1, 1, since, expanded=True)
    assert candidate is not None and denied is None
    assert reserve_next_profile(1, None, None, expanded=True)[1]


def test_wide_search_keeps_mode_and_does_not_advance_on_duplicate(db, monkeypatch):
    db.execute(insert(UsersTable), [profile(2, age=50), profile(3, age=53), profile(4, age=49)])
    monkeypatch.setattr(search, 'observe', AsyncMock())
    monkeypatch.setattr(search, 'track', lambda *_: None)
    sent = AsyncMock()
    monkeypatch.setattr(search, 'send_rich_profile', sent)
    callback = SimpleNamespace(from_user=SimpleNamespace(id=1), bot=AsyncMock(), message=AsyncMock(),
                               answer=AsyncMock(), data='user:main_menu:search')
    callback.bot.get_me.return_value = SimpleNamespace(username='test_bot')
    asyncio.run(search.cb_search(callback))
    sent.assert_not_awaited()
    buttons = callback.message.answer.await_args.kwargs['reply_markup'].inline_keyboard
    callback.data = buttons[0][0].callback_data
    assert callback.data == 'user:search:expand'
    asyncio.run(search.cb_search(callback))
    _, _, candidate, _, keyboard = sent.await_args.args
    callback.data = keyboard.inline_keyboard[0][1].callback_data
    asyncio.run(search.cb_search_reaction(callback))
    assert sent.await_count == 2
    assert db.scalar(text('SELECT action FROM "Swipes"')) == 0
    _update_profile(candidate.user_id, name='Changed')
    asyncio.run(search.cb_search_reaction(callback))
    assert sent.await_count == 2
    assert db.scalar(text('SELECT count(*) FROM "Views"')) == 2


def test_failed_delivery_releases_view(db, monkeypatch):
    db.execute(insert(UsersTable), profile(2))
    callback = SimpleNamespace(from_user=SimpleNamespace(id=1), bot=AsyncMock(), message=AsyncMock(), data='')
    monkeypatch.setattr(search, 'send_rich_profile', AsyncMock(side_effect=RuntimeError('unavailable')))
    monkeypatch.setattr(search, '_send_with_files', AsyncMock(side_effect=RuntimeError('unavailable')))
    asyncio.run(search._send_next_profile(callback))
    assert db.scalar(text('SELECT count(*) FROM "Views"')) == 0
    assert find_next_profile(1).user_id == 2
