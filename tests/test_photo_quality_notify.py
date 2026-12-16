from scripts.photo_quality_notify import image_size, is_low_res
from scripts import photo_quality_notify as notices

import asyncio
import json
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest


def test_image_size_reads_jpeg(tmp_path):
    path = tmp_path / "photo.jpg"
    # SOI + SOF0(17) + precision 8 + height 45 + width 51
    path.write_bytes(
        b"\xff\xd8\xff\xc0\x00\x11\x08\x00\x2d\x00\x33" + b"\x00" * 16
    )
    assert image_size(str(path)) == (51, 45)


def test_image_size_reads_png(tmp_path):
    path = tmp_path / "photo.png"
    path.write_bytes(
        b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"
        + (51).to_bytes(4, "big")
        + (45).to_bytes(4, "big")
        + b"\x08\x02\x00\x00\x00"
    )
    assert image_size(str(path)) == (51, 45)


def test_image_size_unknown_format(tmp_path):
    path = tmp_path / "photo.webp"
    path.write_bytes(b"RIFF....WEBP")
    assert image_size(str(path)) is None


def test_low_res_threshold():
    assert is_low_res(51, 90, 200)
    assert is_low_res(90, 51, 200)
    assert not is_low_res(723, 1280, 200)
    assert not is_low_res(200, 300, 200)


@pytest.mark.parametrize("failed,code", [(0, 0), (1, 1)])
def test_send_exit_status_and_persisted_report(failed, code, tmp_path, monkeypatch):
    target = tmp_path / "report.json"
    monkeypatch.setattr(sys, "argv", ["photo_quality_notify.py", "--mode", "send", "--report", str(target)])
    monkeypatch.setattr(notices, "collect_affected", lambda _: {
        "affected": {1: [(51, 90)], 2: [(51, 90)]}, "current_media": 2,
        "images": 2, "unreadable": 0, "sizes": notices.Counter({"51x90": 2}),
    })
    monkeypatch.setattr(notices, "ensure_notices_table", MagicMock())
    monkeypatch.setattr(notices, "already_notified", lambda: {1})
    send = AsyncMock(return_value={"sent": 1 - failed, "blocked": 0, "failed": failed, "failed_user_ids": [2] if failed else []})
    monkeypatch.setattr(notices, "send_notices", send)
    assert notices.main() == code
    send.assert_awaited_once_with([2])
    report = json.loads(target.read_text(encoding="utf-8"))
    assert report["failed"] == failed
    assert report["pending"] == [2]


def test_send_failure_remains_retryable_while_success_is_marked(monkeypatch):
    import aiogram

    bot = SimpleNamespace(send_message=AsyncMock(side_effect=[RuntimeError("network"), None]), session=SimpleNamespace(close=AsyncMock()))
    monkeypatch.setattr(aiogram, "Bot", MagicMock(return_value=bot))
    monkeypatch.setattr(notices.asyncio, "sleep", AsyncMock())
    marked = MagicMock()
    monkeypatch.setattr(notices, "mark_notified", marked)
    stats = asyncio.run(notices.send_notices([1, 2]))
    assert stats == {"sent": 1, "blocked": 0, "failed": 1, "failed_user_ids": [1]}
    marked.assert_called_once_with(2)
    bot.session.close.assert_awaited_once()


def test_rate_limited_retry_failure_returns_failure_without_marking(monkeypatch):
    import aiogram
    from aiogram.exceptions import TelegramRetryAfter
    from aiogram.methods import SendMessage

    retry = TelegramRetryAfter(method=SendMessage(chat_id=1, text="notice"), message="retry", retry_after=1)
    bot = SimpleNamespace(send_message=AsyncMock(side_effect=[retry, RuntimeError("network")]), session=SimpleNamespace(close=AsyncMock()))
    monkeypatch.setattr(aiogram, "Bot", MagicMock(return_value=bot))
    monkeypatch.setattr(notices.asyncio, "sleep", AsyncMock())
    marked = MagicMock()
    monkeypatch.setattr(notices, "mark_notified", marked)
    stats = asyncio.run(notices.send_notices([1]))
    assert stats["failed"] == 1 and stats["failed_user_ids"] == [1]
    marked.assert_not_called()
    assert bot.send_message.await_count == 2
