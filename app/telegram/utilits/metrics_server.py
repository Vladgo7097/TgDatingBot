"""Простой Prometheus-совместимый эндпоинт метрик на 127.0.0.1:9091/metrics."""

import asyncio
import os
import time

from aiohttp import web
from sqlalchemy import text
from sqlalchemy.orm import Session

from store import Store
from telegram.utilits.audit import run_sync


class Readiness:
    """A recent successful getUpdates proves Telegram polling is operational."""

    def __init__(self):
        self.polling = False
        self.last_success = 0.0
        self.failed = False

    def reset(self):
        self.polling = False
        self.last_success = 0.0
        self.failed = False

    def stop(self):
        self.polling = False

    def worker_failed(self, task):
        if not task.cancelled() and task.exception() is not None:
            self.failed = True

    def success(self):
        self.last_success = time.monotonic()
        self.polling = True

    @property
    def ready(self):
        return self.polling and not self.failed and time.monotonic() - self.last_success < 45


readiness = Readiness()


async def ready_handler(request: web.Request) -> web.Response:
    ready = readiness.ready
    return web.json_response(
        {"ready": ready, "revision": os.environ.get("APP_REVISION", "unknown")},
        status=200 if ready else 503,
        headers={"Cache-Control": "no-store"},
    )


def _collect_metrics() -> str:
    """Синхронный сбор метрик — вызывается в отдельном потоке."""
    lines: list[str] = []
    metrics = Store.metrics.get_all()
    for name, value in sorted(metrics.items()):
        lines.append(f"bot_{name} {value}")

    lines.append(f"bot_moderation_pending {Store.user.count(moderation_status='pending')}")
    lines.append(f"bot_outbox_pending {Store.outbox.count(status='pending')}")
    lines.append(f"bot_outbox_failed {Store.outbox.count(status='failed')}")

    with Session(Store.engine) as session:
        fsm_rows = session.execute(text('SELECT COUNT(*) FROM "FsmStates"')).scalar() or 0
    lines.append(f"bot_fsm_states {fsm_rows}")

    return "\n".join(lines) + "\n"


async def metrics_handler(request: web.Request) -> web.Response:
    # БД-запросы синхронные — не блокируем event loop бота на запросе метрик
    text_response = await run_sync(_collect_metrics)
    return web.Response(text=text_response, content_type="text/plain")


async def metrics_worker() -> None:
    app = web.Application()
    app.router.add_get("/metrics", metrics_handler)
    app.router.add_get("/ready", ready_handler)
    runner = web.AppRunner(app)
    await runner.setup()
    try:
        site = web.TCPSite(runner, "127.0.0.1", 9091)
        await site.start()
        while True:
            await asyncio.sleep(3600)
    finally:
        await runner.cleanup()
