"""Handlers for Telegram's native admin statistics widget."""

from __future__ import annotations

import asyncio
import json
import re
import zlib
from pathlib import Path

from aiogram import Router
from aiogram.types import WidgetQuery

from config import LIST_ADMIN_USER_ID
from store import Store
from telegram.admin.widgets.data import PERIODS, serialize_widget_state

router = Router()
WIDGET_HTML_PATH = Path(__file__).resolve().parents[1] / "widgets" / "stats.html"
_PERIOD_REQUEST = re.compile(r"^period:(24h|7d|30d|all)$")
_ERROR_RESULTS = {
    "forbidden": '{"error":"forbidden"}',
    "invalid": '{"error":"invalid_request"}',
    "unavailable": '{"error":"data_unavailable"}',
    "private": '{"error":"private_chat_only"}',
}


def load_stats_widget_html() -> str:
    """Load and validate the self-contained HTML against Telegram's hard limits."""
    html = WIDGET_HTML_PATH.read_text(encoding="utf-8")
    raw = html.encode("utf-8")
    if not raw or b"\x00" in raw or len(raw) > 32768:
        raise ValueError("Statistics widget HTML is invalid or exceeds 32 KB")
    if len(zlib.compress(raw, level=9)) > 4096:
        raise ValueError("Statistics widget HTML exceeds Telegram's 4 KB compressed limit")
    return html


def _is_admin(user_id: int) -> bool:
    configured = (
        [int(value) for value in LIST_ADMIN_USER_ID]
        if isinstance(LIST_ADMIN_USER_ID, (list, tuple, set))
        else [int(LIST_ADMIN_USER_ID)]
    )
    if user_id in configured:
        return True
    return bool(Store.admin.list(user_id=user_id, limit=1))


def build_stats_widget_state(period: str = "7d") -> str:
    stats = Store.dashboard_stats.get_widget_stats(period)
    return serialize_widget_state(stats, period)


@router.widget_query()
async def stats_widget_query(query: WidgetQuery) -> None:
    """Answer every widget request quickly; re-check admin access on each request."""
    if not _is_admin(query.from_user.id):
        await query.answer(data=_ERROR_RESULTS["forbidden"])
        return

    if query.chat is None or query.chat.type != "private":
        await query.answer(data=_ERROR_RESULTS["private"])
        return

    match = _PERIOD_REQUEST.fullmatch(query.data or "")
    if not match:
        await query.answer(data=_ERROR_RESULTS["invalid"])
        return

    period = match.group(1)
    if period not in PERIODS:
        await query.answer(data=_ERROR_RESULTS["invalid"])
        return

    try:
        result = await asyncio.to_thread(build_stats_widget_state, period)
    except Exception:
        await query.answer(data=_ERROR_RESULTS["unavailable"])
        return

    await query.answer(data=result)
