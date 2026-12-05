"""Serialize compact, validated data for Telegram's HTML widget."""

from __future__ import annotations

import json
from typing import Any

PERIODS = ("24h", "7d", "30d", "all")
MAX_WIDGET_DATA_BYTES = 1024


def serialize_widget_state(stats: dict[str, Any], period: str) -> str:
    """Return compact JSON that fits Telegram's 1024-byte chat_data limit."""
    if period not in PERIODS:
        raise ValueError("Unsupported statistics period")

    labels = [str(value)[:8] for value in stats.get("labels", [])]
    profiles = [max(0, int(value)) for value in stats.get("profiles", [])]
    starts = [max(0, int(value)) for value in stats.get("starts", [])]

    if len(labels) > 30 or len(profiles) != len(labels) or len(starts) != len(labels):
        raise ValueError("Invalid statistics series")

    state = {
        "v": period,
        "t": str(stats.get("updated_at", ""))[:20],
        "u": max(0, int(stats.get("total_users", 0))),
        "a": max(0, int(stats.get("approved_users", 0))),
        "q": max(0, int(stats.get("pending_users", 0))),
        "s": (
            max(0, int(stats.get("starts_total", 0)))
            if period == "all" else sum(starts)
        ),
        "e": (
            max(0, int(stats.get("forbidden_total", 0)))
            if period == "all"
            else sum(max(0, int(value)) for value in stats.get("forbidden", []))
        ),
        "x": labels,
        "r": profiles,
        "z": starts,
    }
    encoded = json.dumps(state, ensure_ascii=False, separators=(",", ":"))
    if len(encoded.encode("utf-8")) > MAX_WIDGET_DATA_BYTES:
        raise ValueError("Statistics payload exceeds Telegram's 1024-byte widget limit")
    return encoded
