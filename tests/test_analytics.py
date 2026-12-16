import asyncio
from contextlib import nullcontext
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select

from store import Store
from store.analytics import forget, record, touch
from store.models import AnalyticsEvent, DailyActivity, ReportSubscription, UsersTable
from store.repositories import PaymentsRepository
from store.reports import bounds, load
from telegram.admin.handlers import panel
from telegram.admin.handlers import reports
from telegram.admin.handlers.reports import claim_reports, finish_report
from telegram.user.handlers import likes, search
from telegram.utilits.dashboard import chart, render
from telegram.utilits import contact_delivery


@pytest.fixture
def db():
    with Store.engine.connect() as conn:
        with conn.begin() as transaction:
            yield conn
            transaction.rollback()


def test_kyiv_yesterday_has_23_hours_at_spring_transition():
    start, stop = bounds('yesterday', datetime(2025, 3, 31, 12))
    assert start == datetime(2025, 3, 29, 22)
    assert stop - start == timedelta(hours=23)


@pytest.mark.parametrize('now, hours', [(datetime(2025, 3, 31, 12), 23), (datetime(2025, 10, 27, 12), 25)])
def test_trend_counts_elapsed_kyiv_hours(db, now, hours):
    events = AnalyticsEvent.__table__
    db.execute(events.insert().values(kind='collection_started', created_at=datetime(2025, 1, 1)))
    if hours == 25:
        for hour in (0, 1):
            db.execute(events.insert().values(kind='match', created_at=datetime(2025, 10, 26, hour, 15)))
    trend = load(db, 'trend', 'yesterday', now)
    assert len(trend['buckets']) == hours
    repeated = [row[3] for row in trend['buckets'] if row[0].hour == 3]
    assert repeated == ([1, 1] if hours == 25 else [])
    if hours == 25:
        text = render('trend', 'yesterday', trend)
        assert '03:00 +0300' in text and '03:00 +0200' in text


def test_funnel_requires_order_and_counts_both_people(db):
    now = datetime(2040, 2, 2, 12)
    def event(kind, uid, minute, peer=None):
        db.execute(AnalyticsEvent.__table__.insert().values(
            user_id=uid, peer_id=peer, kind=kind, created_at=now-timedelta(minutes=minute)))

    for uid in [11, 12, 13]:
        event('start', uid, 30)
        event('consent', uid, 29)
        event('registration', uid, 28)
        event('registration', uid, 27)
        event('media', uid, 26 if uid != 13 else 31)
        event('profile', uid, 25)
        event('view', uid, 24)
        event('like', uid, 23)
    event('match', 11, 22, 12)
    event('contacts', 12, 20, 11)
    assert tuple(load(db, 'funnel', 'today', now)['steps']) == (3,3,3,2,2,2,2,2,2)
    assert load(db, 'dating', 'today', now)['counts']['contacts'] == 1
    trend = load(db, 'trend', 'today', now)
    assert sum(row[4] for row in trend['buckets']) == 1
    assert chart(trend).startswith(b'\x89PNG')


def test_retention_excludes_incomplete_days_and_duplicate_activity(db):
    now = datetime(2041, 1, 9, 10)
    for uid, days in [(11, 8), (12, 7)]:
        db.execute(AnalyticsEvent.__table__.insert().values(
            user_id=uid, kind='start', created_at=now-timedelta(days=days)))
    for hour in (2, 1, 3):
        touch(db, 11, now-timedelta(days=1, hours=hour))
    assert load(db, 'retention', '30d', now)['retention'] == [(1,2,0), (7,1,1), (30,0,0)]
    assert load(db, 'home', 'yesterday', now)['period_active'] == 1


def test_forget_keeps_anonymous_totals_and_deduplicates(db):
    uid = 9723139991
    for _ in range(2):
        record(db, 'view', uid, peer_id=32, key='test-analytics-duplicate', source='search')
    record(db, 'match', 32, peer_id=uid, key='test-analytics-match')
    touch(db, uid, datetime(2041,1,1))
    forget(db, uid)
    events = db.execute(select(AnalyticsEvent.user_id, AnalyticsEvent.peer_id).where(
        AnalyticsEvent.event_key.like('%:test-analytics-%')).order_by(AnalyticsEvent.id)).all()
    assert events == [(None,32), (32,None)]
    assert db.scalar(select(DailyActivity.id).where(DailyActivity.user_id == uid)) is None


@pytest.mark.parametrize('fail, expected', [(False, 'contacts'), (True, 'contact_error')])
def test_contacts_require_two_successful_sends(monkeypatch, fail, expected):
    states = _contact_jobs(monkeypatch, 11)
    sender = AsyncMock(side_effect=[None, RuntimeError('send failed')] if fail else [None, None])
    monkeypatch.setattr(contact_delivery, '_send_contact', sender)
    observer = AsyncMock()
    monkeypatch.setattr(contact_delivery, 'observe', observer)
    result = asyncio.run(contact_delivery.deliver_match_contacts(AsyncMock(), 11))
    assert result is (not fail)
    assert states == {1: 'sent', 2: 'pending' if fail else 'sent'}
    assert sender.await_count == 2
    observer.assert_awaited_once_with(expected, 7, peer_id=8, key='contact-match:11')


def _contact_jobs(monkeypatch, match_id):
    states = {1: 'pending', 2: 'pending'}
    rows = [SimpleNamespace(id=1, recipient_id=7, target_id=8),
            SimpleNamespace(id=2, recipient_id=8, target_id=7)]
    pair = SimpleNamespace(first_revealed=False, second_revealed=False), 7, 8
    monkeypatch.setattr(contact_delivery, '_enqueue', lambda *_: True)
    monkeypatch.setattr(contact_delivery, '_rows', lambda *_: rows)
    monkeypatch.setattr(contact_delivery, '_current_pair', lambda *_: pair)
    monkeypatch.setattr(contact_delivery, '_claim', lambda row_id, **kw: 'token' if states[row_id] == 'pending' else None)
    monkeypatch.setattr(contact_delivery, '_finish', lambda row_id, token, state: states.__setitem__(row_id, state))
    monkeypatch.setattr(contact_delivery, '_complete', lambda *_: all(value == 'sent' for value in states.values()))
    return states


@pytest.mark.parametrize('owner, chat', [(False,7), (True,-100)])
def test_finance_requires_private_owner_chat(monkeypatch, owner, chat):
    monkeypatch.setattr(panel, '_is_super_admin', lambda uid: owner)
    callback = SimpleNamespace(data='stats:money:today', from_user=SimpleNamespace(id=7),
                               answer=AsyncMock(), message=SimpleNamespace(chat=SimpleNamespace(id=chat)))
    asyncio.run(panel.cb_panel_stats(callback, None))
    assert callback.answer.await_args.kwargs['show_alert'] is True


def test_no_fabricated_history(db):
    data = load(db, 'home', 'yesterday', datetime(2000, 1, 1))
    assert 'нет истории' in render('home', 'yesterday', data)


def test_direct_match_includes_text_fallback(monkeypatch):
    states = _contact_jobs(monkeypatch, 42)
    monkeypatch.setattr(contact_delivery, 'send_rich_match', AsyncMock(side_effect=[None, RuntimeError()]))
    observer = AsyncMock()
    monkeypatch.setattr(contact_delivery, 'observe', observer)
    bot = AsyncMock()
    bot.get_chat.return_value = SimpleNamespace(username='friend')
    assert asyncio.run(contact_delivery.deliver_match_contacts(bot, 42))
    bot.send_message.assert_awaited_once()
    assert bot.send_message.await_args.kwargs['protect_content'] is True
    assert 'https://t.me/friend' in bot.send_message.await_args.kwargs['text']
    assert states == {1: 'sent', 2: 'sent'}
    observer.assert_awaited_once_with('contacts', 7, peer_id=8, key='contact-match:42')


def test_report_claim_survives_worker_restart(db):
    engine = SimpleNamespace(begin=lambda: nullcontext(db))
    now = datetime(2041, 1, 1, 7)
    day = now.date()
    uid = 984222111
    db.execute(ReportSubscription.__table__.insert().values(user_id=uid))

    def claims(stamp):
        return [r for r in claim_reports(stamp.date(), engine, stamp) if r.user_id == uid]

    first, = claims(now)
    assert not claims(now + timedelta(minutes=1))
    retry, = claims(now + timedelta(minutes=5))
    finish_report(first, day, engine)
    assert db.scalar(select(ReportSubscription.last_report).where(ReportSubscription.user_id == uid)) is None
    finish_report(retry, day, engine)
    assert not claims(now + timedelta(hours=1))
    assert claims(now + timedelta(days=1))


def test_report_only_marked_after_success(monkeypatch):
    claim = SimpleNamespace(user_id=7)
    day = datetime(2041, 1, 1).date()
    monkeypatch.setattr(reports, '_is_super_admin', lambda uid: True)
    monkeypatch.setattr(reports, 'show_dashboard', AsyncMock(side_effect=[TimeoutError(), 123]))
    completed = []
    monkeypatch.setattr(reports, 'finish_report', lambda *args: completed.append(args))
    with pytest.raises(TimeoutError):
        asyncio.run(reports.send_report(None, claim, day))
    assert not completed
    asyncio.run(reports.send_report(None, claim, day))
    assert completed == [(claim, day)]


def test_duplicate_stars_and_refund_are_counted_once(db):
    uid = 945111911
    db.execute(UsersTable.__table__.insert().values(
        user_id=uid, name='Test', city='Test', age=25, sex=True, text='',
        expire_subscription_date=datetime(2025, 1, 1)))
    payments = PaymentsRepository(SimpleNamespace(begin=lambda: nullcontext(db)))
    fields = dict(user_id=uid, charge_id='test-analytics-charge', payment_type='sub',
                  payload='', amount=120, currency='XTR', plan_id=30)
    assert payments.register_stars(**fields)
    assert not payments.register_stars(**fields)
    payment_id = db.scalar(select(payments.model.id).where(payments.model.user_id == uid))
    payments.mark_refunded(payment_id)
    payments.mark_refunded(payment_id)
    assert db.execute(select(AnalyticsEvent.kind, AnalyticsEvent.amount).where(
        AnalyticsEvent.user_id == uid).order_by(AnalyticsEvent.id)).all() == [('purchase',120), ('refund',120)]
