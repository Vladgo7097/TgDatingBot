"""Runtime failure paths; all external services are replaced with local fakes."""

import asyncio
import json
import logging
import threading
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from aiogram import Bot, Dispatcher
from aiogram.filters import StateFilter
from aiogram.fsm.storage.base import StorageKey
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.methods import GetMe, GetUpdates
from aiogram.types import Message, Update, User

import main
import telegram.bot as bot_module
import telegram.storage as storage_module
import telegram.utilits.audit as audit
import telegram.utilits.deepseek_worker as deepseek
import telegram.utilits.es_sync as es_sync
import telegram.utilits.log_limiter as log_limiter
import telegram.utilits.metrics as metrics
import telegram.utilits.metrics_server as metrics_server
from setup_logger import setup_logger
from telegram.middlewares.rate_limit import RateLimitMiddleware
from telegram.storage import PostgresStorage

# No fixture may open a database for these failure-path tests.
pytestmark = pytest.mark.no_database


def test_payment_routes_through_exhausted_limit_with_active_fsm(monkeypatch):
    from telegram.user.handlers import subscription
    from telegram.user.states.profile import ProfileStates

    calls = []

    def unexpected_hit(*args):
        raise AssertionError("charged payments must not query the rate limiter")

    def record(message, *args):
        calls.append(message.successful_payment.telegram_payment_charge_id)
        return False  # Idempotent replay stops before any other repositories.

    monkeypatch.setattr(subscription.Store.payment, "get_order", lambda payload: None)
    monkeypatch.setattr(subscription, "_record_stars_payment", record)
    monkeypatch.setattr(subscription.Store.rate_limit, "hit", unexpected_hit)
    monkeypatch.setattr(Message, "answer", AsyncMock())

    async def scenario():
        bot = Bot("123456789:ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijk")
        dp = Dispatcher(storage=MemoryStorage())
        dp.message.middleware(RateLimitMiddleware(limit=0))
        # Copy the actual payment route/filter without reparenting global routers.
        route = next(h for h in subscription.router.message.handlers if h.callback is subscription.successful_payment)
        dp.message.register(route.callback, *(f.callback for f in route.filters))

        async def profile_answer(message):
            raise AssertionError("payment was consumed by the active profile step")

        dp.message.register(profile_answer, StateFilter(ProfileStates.waiting_name))
        context = dp.fsm.get_context(bot=bot, chat_id=123, user_id=123)
        await context.set_state(ProfileStates.waiting_name)
        update = Update.model_validate({
            "update_id": 1,
            "message": {
                "message_id": 1, "date": 1700000000,
                "chat": {"id": 123, "type": "private"},
                "from": {"id": 123, "is_bot": False, "first_name": "Test"},
                "successful_payment": {
                    "currency": "XTR", "total_amount": 1,
                    "invoice_payload": "anon:123",
                    "telegram_payment_charge_id": "paid-charge",
                    "provider_payment_charge_id": "",
                },
            },
        })
        try:
            await dp.feed_update(bot, update)
            assert await context.get_state() == ProfileStates.waiting_name.state
        finally:
            await dp.storage.close()
            await bot.session.close()

    asyncio.run(scenario())
    assert calls == ["paid-charge"]


def test_readiness_requires_successful_getupdates_and_recovers(monkeypatch):
    ready = metrics_server.Readiness()
    monkeypatch.setattr(bot_module, "readiness", ready)
    monkeypatch.setattr(metrics_server, "readiness", ready)
    monkeypatch.setenv("APP_REVISION", "test-revision")

    async def scenario():
        async def success(bot, method):
            return []

        async def failure(bot, method):
            raise OSError("Telegram unavailable")

        assert (await metrics_server.ready_handler(None)).status == 503
        await bot_module.polling_readiness(success, None, GetMe())
        assert not ready.ready
        await bot_module.polling_readiness(success, None, GetUpdates())
        response = await metrics_server.ready_handler(None)
        assert response.status == 200
        assert json.loads(response.text) == {"ready": True, "revision": "test-revision"}
        with pytest.raises(OSError):
            await bot_module.polling_readiness(failure, None, GetUpdates())
        assert not ready.ready
        await bot_module.polling_readiness(success, None, GetUpdates())
        assert ready.ready
        ready.last_success -= 46
        assert not ready.ready
        ready.success()

        async def crash():
            raise RuntimeError("worker failed")

        task = asyncio.create_task(crash())
        await asyncio.gather(task, return_exceptions=True)
        ready.worker_failed(task)
        ready.success()
        assert not ready.ready  # A poll cannot conceal a failed worker.

    asyncio.run(scenario())


def test_ready_http_endpoint_uses_status_without_database(monkeypatch):
    from aiohttp import web
    from aiohttp.test_utils import TestClient, TestServer

    ready = metrics_server.Readiness()
    monkeypatch.setattr(metrics_server, "readiness", ready)

    async def scenario():
        app = web.Application()
        app.router.add_get("/ready", metrics_server.ready_handler)
        async with TestClient(TestServer(app)) as client:
            response = await client.get("/ready")
            assert response.status == 503
            ready.success()
            response = await client.get("/ready")
            assert response.status == 200
            ready.stop()
            assert (await client.get("/ready")).status == 503

    asyncio.run(scenario())


def test_failed_telegram_setup_never_starts_polling(monkeypatch):
    ready = metrics_server.Readiness()
    monkeypatch.setattr(bot_module, "readiness", ready)
    setup = AsyncMock(side_effect=OSError("commands setup failed"))
    monkeypatch.setattr(bot_module, "setup_commands", setup)
    dating = bot_module.DatingBot.__new__(bot_module.DatingBot)
    dating.bot = SimpleNamespace(me=AsyncMock())
    dating.dp = SimpleNamespace(start_polling=AsyncMock())
    with pytest.raises(OSError, match="commands setup failed"):
        asyncio.run(dating.start())
    setup.assert_awaited_once_with(dating.bot, strict=True)
    dating.dp.start_polling.assert_not_called()
    assert not ready.ready


def test_start_waits_for_active_update_before_closing_resources(monkeypatch):
    calls = []
    monkeypatch.setattr(bot_module, "setup_commands", AsyncMock())
    fake_store = SimpleNamespace(
        metrics=SimpleNamespace(flush=lambda: calls.append("flush")),
        engine=SimpleNamespace(dispose=lambda: calls.append("dispose")),
    )
    monkeypatch.setattr(main, "Store", fake_store)

    async def scenario():
        entered, finish = asyncio.Event(), asyncio.Event()
        bot = Bot("123456789:ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijk")
        monkeypatch.setattr(bot, "me", AsyncMock(return_value=User(id=123456789, is_bot=True, first_name="Test")))
        monkeypatch.setattr(bot.session, "close", AsyncMock(side_effect=lambda: calls.append("session")))
        dp = Dispatcher(storage=MemoryStorage())

        async def handler(message):
            entered.set()
            await finish.wait()
            calls.append("handler")

        dp.message.register(handler)

        async def updates(*args, **kwargs):
            yield Update.model_validate({"update_id": 1, "message": {
                "message_id": 1, "date": 1700000000, "text": "hello",
                "chat": {"id": 1, "type": "private"},
                "from": {"id": 1, "is_bot": False, "first_name": "Test"},
            }})
            await asyncio.Event().wait()

        monkeypatch.setattr(dp, "_listen_updates", updates)
        dating = bot_module.DatingBot.__new__(bot_module.DatingBot)
        dating.bot, dating.dp = bot, dp
        running = asyncio.create_task(dating.start())
        await asyncio.wait_for(entered.wait(), 2)
        stopping = asyncio.create_task(dp.stop_polling())
        await asyncio.sleep(0)
        assert not running.done()
        assert not calls
        finish.set()
        await asyncio.wait_for(stopping, 2)
        await asyncio.wait_for(running, 2)
        assert calls == ["handler"]
        await main.shutdown(dating, [])

    asyncio.run(scenario())
    assert calls == ["handler", "flush", "session", "dispose"]


def test_cancelled_io_finishes_before_shutdown_disposes_engine(monkeypatch):
    entered, finish = threading.Event(), threading.Event()
    calls = []

    def blocking():
        entered.set()
        assert finish.wait(2)
        calls.append("sql")

    monkeypatch.setattr(main, "Store", SimpleNamespace(
        metrics=SimpleNamespace(flush=lambda: calls.append("flush")),
        engine=SimpleNamespace(dispose=lambda: calls.append("dispose")),
    ))
    bot = SimpleNamespace(bot=SimpleNamespace(session=SimpleNamespace(close=AsyncMock())))

    async def scenario():
        io = asyncio.create_task(audit.run_sync(blocking))
        while not entered.is_set():
            await asyncio.sleep(0)
        shutdown = asyncio.create_task(main.shutdown(bot, [io]))
        await asyncio.sleep(0)
        io.cancel()  # A second cancellation must not abandon the SQL thread.
        assert not shutdown.done()
        assert not calls
        finish.set()
        await asyncio.wait_for(shutdown, 2)
        assert io.cancelled()

    try:
        asyncio.run(scenario())
    finally:
        finish.set()
    assert calls == ["sql", "flush", "dispose"]


def test_audit_sql_does_not_block_event_loop_and_propagates_failure(monkeypatch):
    entered, finish = threading.Event(), threading.Event()

    def log(**kwargs):
        entered.set()
        assert finish.wait(2)
        raise OSError("SQL unavailable")

    monkeypatch.setattr(audit.Store.admin_action, "log", log)

    async def scenario():
        task = asyncio.create_task(audit.log_admin_action(1, "ban", 2))
        while not entered.is_set():
            await asyncio.sleep(0)
        assert not task.done()
        finish.set()
        with pytest.raises(OSError, match="SQL unavailable"):
            await task

    try:
        asyncio.run(scenario())
    finally:
        finish.set()


def test_shutdown_drains_legacy_to_thread_before_disposal(monkeypatch):
    entered, finish = threading.Event(), threading.Event()
    calls = []

    def old_worker_sql():
        entered.set()
        assert finish.wait(2)
        calls.append("legacy-sql")

    monkeypatch.setattr(main, "Store", SimpleNamespace(
        metrics=SimpleNamespace(flush=lambda: None),
        engine=SimpleNamespace(dispose=lambda: calls.append("dispose")),
    ))
    bot = SimpleNamespace(bot=SimpleNamespace(session=SimpleNamespace(close=AsyncMock())))

    async def scenario():
        executor = ThreadPoolExecutor(max_workers=2)
        asyncio.get_running_loop().set_default_executor(executor)
        task = asyncio.create_task(asyncio.to_thread(old_worker_sql))
        while not entered.is_set():
            await asyncio.sleep(0)
        shutdown = asyncio.create_task(main.shutdown(bot, [task], executor=executor))
        # Cancellation of plain to_thread completes its Task before its thread.
        while not task.done():
            await asyncio.sleep(0)
        assert task.cancelled()
        assert not calls
        finish.set()
        await asyncio.wait_for(shutdown, 2)

    try:
        asyncio.run(scenario())
    finally:
        finish.set()
    assert calls == ["legacy-sql", "dispose"]


def test_main_initializes_and_manages_contact_delivery(monkeypatch):
    from store.models import BaseTable
    import telegram.admin.handlers.reports as reports

    assert "ContactDeliveries" in BaseTable.metadata.tables
    assert "ContactDeliveryEpoch" in BaseTable.metadata.tables
    calls = []
    monkeypatch.setattr(main, "Store", SimpleNamespace(
        init_db=lambda: calls.append("db"),
        metrics=SimpleNamespace(flush=lambda: None),
        engine=SimpleNamespace(dispose=lambda: calls.append("dispose")),
    ))
    monkeypatch.setattr(main, "configure_database_timeouts", lambda engine: None)
    monkeypatch.setattr(main, "initialize_contact_delivery", lambda: calls.append("contacts-init"))
    monkeypatch.setattr(main, "ensure_index", lambda: None)

    async def scenario():
        started = asyncio.Event()
        telegram_bot = SimpleNamespace(session=SimpleNamespace(close=AsyncMock()))

        async def worker(*args):
            await asyncio.Event().wait()

        async def contacts(bot):
            assert bot is telegram_bot
            assert calls[:2] == ["db", "contacts-init"]
            started.set()
            try:
                await asyncio.Event().wait()
            finally:
                calls.append("contacts-stopped")

        class FakeDatingBot:
            def __init__(self):
                self.bot = telegram_bot

            async def start(self):
                await asyncio.wait_for(started.wait(), 2)

        monkeypatch.setattr(bot_module, "DatingBot", FakeDatingBot)
        for name in ("sync_worker", "monitor_worker", "metrics_worker", "metrics_flush_worker",
                     "deepseek_worker", "refresh_legacy_centers"):
            monkeypatch.setattr(main, name, worker)
        monkeypatch.setattr(reports, "daily_reports", worker)
        monkeypatch.setattr(main, "contact_delivery_worker", contacts)
        await main.main()

    asyncio.run(scenario())
    assert calls == ["db", "contacts-init", "contacts-stopped", "dispose"]


def test_fsm_cache_evicts_expired_empty_and_excess_entries(monkeypatch):
    clock = [100.0]
    monkeypatch.setattr(storage_module.time, "monotonic", lambda: clock[0])
    storage = PostgresStorage()
    storage._CACHE_MAX_SIZE = 2
    storage._remember("first", "s", {"medias": [1]})
    copy = storage._cached("first")[1]
    copy["medias"].append(2)
    assert storage._cached("first")[1] == {"medias": [1]}
    storage._remember("second", "s", {})
    storage._remember("third", "s", {})
    assert set(storage._cache) == {"second", "third"}
    clock[0] += 4
    assert storage._cached("third") is None
    storage._remember("fourth", "s", {})
    assert list(storage._cache) == ["fourth"]
    storage._remember("fourth", None, {})
    assert not storage._cache


def test_fsm_waiter_reads_current_state_and_keeps_both_album_photos(monkeypatch):
    persisted = {"state": "photos", "data": {"medias": []}}
    storage = PostgresStorage()
    monkeypatch.setattr(storage, "_read", lambda key: (persisted["state"], persisted["data"].copy()))
    monkeypatch.setattr(storage, "_write_data", lambda key, data: persisted.update(data=data))
    isolation = storage.create_isolation()
    monkeypatch.setattr(isolation, "_try_lock", lambda value: SimpleNamespace(close=lambda: None))
    key = StorageKey(bot_id=1, chat_id=2, user_id=3)

    async def scenario():
        first_entered, finish_first = asyncio.Event(), asyncio.Event()

        async def album_photo(file_id):
            async with isolation.lock(key):
                state = await storage.get_state(key)
                data = await storage.get_data(key)
                if file_id == "first":
                    first_entered.set()
                    await finish_first.wait()
                else:
                    assert state == "updated-by-other-process"
                data["medias"].append(file_id)
                await storage.set_data(key, data)

        first = asyncio.create_task(album_photo("first"))
        await first_entered.wait()
        second = asyncio.create_task(album_photo("second"))
        await asyncio.sleep(0)
        persisted["state"] = "updated-by-other-process"
        finish_first.set()
        await asyncio.gather(first, second)
        assert persisted["data"]["medias"] == ["first", "second"]
        assert not isolation._locks
        assert not storage._cache
        await isolation.close()

    asyncio.run(scenario())


def test_cancelled_fsm_lock_acquisition_releases_connection(monkeypatch):
    entered, finish = threading.Event(), threading.Event()
    closed = []
    storage = PostgresStorage()
    isolation = storage.create_isolation()

    def acquire(value):
        entered.set()
        assert finish.wait(2)
        return SimpleNamespace(close=lambda: closed.append(True))

    monkeypatch.setattr(isolation, "_try_lock", acquire)

    async def scenario():
        async def handler():
            async with isolation.lock(StorageKey(bot_id=1, chat_id=2, user_id=3)):
                raise AssertionError("cancelled update entered handler")

        task = asyncio.create_task(handler())
        while not entered.is_set():
            await asyncio.sleep(0)
        task.cancel()
        await asyncio.sleep(0)
        task.cancel()
        await asyncio.sleep(0)
        finish.set()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert not isolation._locks
        await isolation.close()

    try:
        asyncio.run(scenario())
    finally:
        finish.set()
    assert closed == [True]


def test_outbox_continues_batch_when_mark_failed_also_fails(monkeypatch):
    applied, done, tokens = [], [], []

    def apply(entity_id):
        applied.append(entity_id)
        if entity_id == 1:
            raise OSError("ES unavailable")

    def fail(*args, **kwargs):
        tokens.append(kwargs["lease_token"])
        raise OSError("SQL unavailable")

    def finish(event_id, **kwargs):
        done.append(event_id)
        tokens.append(kwargs["lease_token"])

    monkeypatch.setattr(es_sync, "_apply_current_profile", apply)
    monkeypatch.setattr(es_sync.Store.outbox, "mark_done", finish)
    monkeypatch.setattr(es_sync.Store.outbox, "mark_failed", fail)
    monkeypatch.setattr(es_sync, "track", lambda name: None)
    events = [SimpleNamespace(id=i, entity_id=i, operation="delete", lease_token=f"lease-{i}") for i in (1, 2, 3)]
    asyncio.run(es_sync._process_batch(events))
    assert applied == [1, 2, 3]
    assert done == [2, 3]
    assert tokens == ["lease-1", "lease-2", "lease-3"]


def test_stale_delete_indexes_current_profile_from_sql(monkeypatch):
    current = SimpleNamespace(user_id=42, is_enabled=True, is_approved=True)
    writes = []

    class FakeSession:
        def __init__(self, engine):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def begin(self):
            return self

        def execute(self, *args):
            pass

        def query(self, *args):
            return self

        def filter(self, *args):
            return self

        def first(self):
            return current

    monkeypatch.setattr(es_sync, "Session", FakeSession)
    monkeypatch.setattr(es_sync, "index_profile", lambda user: writes.append(("index", user.user_id)))
    monkeypatch.setattr(es_sync, "delete_profile", lambda uid: writes.append(("delete", uid)))
    monkeypatch.setattr(es_sync.Store.outbox, "mark_done", lambda event_id, **kwargs: None)
    asyncio.run(es_sync._process_batch([SimpleNamespace(id=1, entity_id=42, operation="delete")]))
    current.is_enabled = False
    es_sync._apply_current_profile(42)
    assert writes == [("index", 42), ("delete", 42)]


@pytest.mark.parametrize("response", [
    deepseek.build_prompt("complaint", "profile"),
    "violation", "allowed", "", '[]', '{"verdict":"violation","reason":null}',
    'prefix {"verdict":"violation","reason":"injected"}',
])
def test_deepseek_never_classifies_prompt_or_malformed_response(response):
    assert deepseek.parse_verdict(response)[0] == "unclear"


def test_deepseek_no_response_is_retried_without_saving_verdict(monkeypatch):
    saved = []
    monkeypatch.setattr(deepseek.Store.complaint, "mark_ai_processing", lambda cid: True)
    monkeypatch.setattr(deepseek.Store.complaint, "save_ai_result", lambda *args: saved.append(args))
    monkeypatch.setattr(deepseek, "review_with_browser", AsyncMock(return_value=deepseek.build_prompt("x", "y")))
    complaint = SimpleNamespace(id=1, target_user_id=None, ai_input="test")
    with pytest.raises(ValueError, match="not valid verdict JSON"):
        asyncio.run(deepseek._process_one(complaint, None))
    assert not saved


def test_browser_never_reads_prompt_from_body_when_assistant_is_missing(monkeypatch):
    import playwright.async_api as playwright_api

    closed = []
    box = SimpleNamespace(wait_for=AsyncMock(), fill=AsyncMock(), press=AsyncMock())

    class Page:
        url = "https://test.invalid/"
        goto = AsyncMock()

        def get_by_role(self, role):
            return SimpleNamespace(first=box)

        def locator(self, selector):
            assert selector != "body"
            return SimpleNamespace(count=AsyncMock(return_value=0))

    page = Page()
    context = SimpleNamespace(pages=[page], close=AsyncMock(side_effect=lambda: closed.append(True)))
    browser = SimpleNamespace(launch_persistent_context=AsyncMock(return_value=context))

    class Playwright:
        async def __aenter__(self):
            return SimpleNamespace(chromium=browser)

        async def __aexit__(self, *args):
            pass

    monkeypatch.setattr(playwright_api, "async_playwright", Playwright)
    monkeypatch.setattr(deepseek.config, "DEEPSEEK_TIMEOUT_SEC", 0)
    monkeypatch.setattr(deepseek, "_profile_path", lambda: "unused-profile")
    with pytest.raises(TimeoutError, match="assistant"):
        asyncio.run(deepseek.review_with_browser(deepseek.build_prompt("x", "y")))
    assert closed == [True]


def test_metrics_flush_requested_in_handler_is_deferred(monkeypatch):
    calls = []
    monkeypatch.setattr(metrics.Store.metrics, "increment", lambda *args: calls.append("increment"))
    monkeypatch.setattr(metrics.Store.metrics, "flush", lambda: calls.append("flush"))

    async def scenario():
        metrics.track("blocked", flush=True)

    asyncio.run(scenario())
    assert calls == ["increment"]
    metrics.track("blocked", flush=True)
    assert calls == ["increment", "increment", "flush"]


def test_log_limiter_bounds_cardinality_and_expires(monkeypatch):
    clock = [100.0]
    monkeypatch.setattr(log_limiter.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(log_limiter, "_MAX_KEYS", 3)
    monkeypatch.setattr(log_limiter, "_LAST_SENT", log_limiter.OrderedDict())
    logger = SimpleNamespace(warning=lambda message: None)
    for i in range(10):
        log_limiter.warn_limited(logger, str(i), "failure")
    assert len(log_limiter._LAST_SENT) == 3
    clock[0] += 61
    log_limiter.warn_limited(logger, "new", "failure")
    assert list(log_limiter._LAST_SENT) == ["new"]


def test_logger_rotates_and_setup_is_idempotent(tmp_path, monkeypatch):
    from logging.handlers import RotatingFileHandler

    monkeypatch.chdir(tmp_path)
    logger = setup_logger("audit-runtime", get_handler=False)
    try:
        assert setup_logger("audit-runtime", get_handler=False) is logger
        handlers = [h for h in logger.handlers if isinstance(h, RotatingFileHandler)]
        assert len(handlers) == 1
        handler = handlers[0]
        assert handler.backupCount == 5
        handler.maxBytes = 80
        for _ in range(20):
            logger.warning("x" * 50)
        assert (tmp_path / "log" / "audit-runtime.log.1").exists()
        assert len(list((tmp_path / "log").iterdir())) <= 6
    finally:
        for handler in list(logger.handlers):
            handler.close()
            logger.removeHandler(handler)
