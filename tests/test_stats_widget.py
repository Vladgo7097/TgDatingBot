import json
import zlib
from pathlib import Path

import pytest

from telegram.admin.widgets.data import serialize_widget_state
from store import Store


def _sample_stats(points=30):
    return {
        "updated_at": "05.12.2026 12:30",
        "total_users": 142,
        "approved_users": 108,
        "pending_users": 4,
        "starts_total": 196,
        "forbidden_total": 12,
        "labels": [f"{i:02d}.12" for i in range(points)],
        "profiles": [i % 9 for i in range(points)],
        "starts": [i % 17 for i in range(points)],
        "forbidden": [i % 3 for i in range(points)],
    }


def test_widget_state_is_valid_compact_json_under_telegram_limit():
    encoded = serialize_widget_state(_sample_stats(), "30d")
    assert len(encoded.encode("utf-8")) <= 1024
    state = json.loads(encoded)
    assert state["v"] == "30d"
    assert state["u"] == 142
    assert state["a"] == 108
    assert state["e"] == sum(_sample_stats()["forbidden"])
    assert len(state["x"]) == len(state["r"]) == len(state["z"]) == 30
    all_time = json.loads(serialize_widget_state(_sample_stats(), "all"))
    assert all_time["s"] == _sample_stats()["starts_total"]
    assert all_time["e"] == _sample_stats()["forbidden_total"]


def test_widget_state_rejects_unknown_period_and_mismatched_series():
    with pytest.raises(ValueError):
        serialize_widget_state(_sample_stats(), "90d")

    bad = _sample_stats()
    bad["starts"] = [1]
    with pytest.raises(ValueError):
        serialize_widget_state(bad, "30d")


def test_widget_html_meets_telegram_size_and_sandbox_rules():
    path = (
        Path(__file__).resolve().parents[1]
        / "app" / "telegram" / "admin" / "widgets" / "stats.html"
    )
    raw = path.read_bytes()
    assert 0 < len(raw) <= 32768
    assert b"\x00" not in raw
    assert len(zlib.compress(raw, level=9)) <= 4096
    html = raw.decode("utf-8").lower()
    assert "<script src=" not in html
    assert "<form" not in html
    assert "<input" not in html
    assert "w.request(" in html.lower()


def test_dashboard_stats_queries_all_supported_periods():
    expected_lengths = {"24h": 24, "7d": 7, "30d": 30, "all": 12}
    for period, expected_length in expected_lengths.items():
        stats = Store.dashboard_stats.get_widget_stats(period)
        assert len(stats["labels"]) == expected_length
        assert len(stats["profiles"]) == expected_length
        assert len(stats["starts"]) == expected_length
        assert len(stats["forbidden"]) == expected_length
        assert stats["total_users"] >= 0
        assert stats["approved_users"] >= 0
        assert stats["starts_total"] >= 0
        assert stats["forbidden_total"] >= 0
