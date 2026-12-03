"""Простой Prometheus-совместимый эндпоинт метрик на 127.0.0.1:9091/metrics."""

import asyncio

from aiohttp import web
from sqlalchemy import text
from sqlalchemy.orm import Session

from store import Store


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
    text_response = await asyncio.to_thread(_collect_metrics)
    return web.Response(text=text_response, content_type="text/plain")


async def metrics_worker() -> None:
    app = web.Application()
    app.router.add_get("/metrics", metrics_handler)
    runner = web.AppRunner(app)
    await runner.setup()
    try:
        site = web.TCPSite(runner, "127.0.0.1", 9091)
        await site.start()
        while True:
            await asyncio.sleep(3600)
    finally:
        await runner.cleanup()
