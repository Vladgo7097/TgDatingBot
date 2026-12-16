#!/usr/bin/env python3
"""Аудит и уведомление владельцев анкет с фото низкого разрешения.

Причина: обработчик анкеты сохранял file_id самого маленького размера
(message.photo[0], ~51x90). Telegram Bot API отдаёт только тот размер, на
который указывает file_id, поэтому старые файлы нельзя восстановить в большем
разрешении — владельцу нужно загрузить фото заново.

Режимы:
    --mode audit  — только посчитать затронутые анкеты и размеры файлов.
    --mode send   — отправить владельцам уведомление с кнопкой «Обновить фото».

Повторная отправка исключается таблицей PhotoQualityNotices.
"""

import argparse
import asyncio
import json
import os
import sys
from collections import Counter
from pathlib import Path

# Скрипт запускается и как `python scripts/...`, и как `python -m scripts....`
APP_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if APP_DIR not in sys.path:
    sys.path.insert(0, APP_DIR)

from sqlalchemy import text

from config import BOT_TOKEN
from store import Store

IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".gif"}
DEFAULT_THRESHOLD = 200
NOTICE_TEXT = (
    "Здравствуйте! Мы исправили ошибку в боте: раньше фотографии анкеты "
    "сохранялись в низком разрешении.\n\n"
    "К сожалению, старые файлы восстановить нельзя — их нужно загрузить "
    "заново. Нажмите «Обновить фото» и отправьте фотографии ещё раз: "
    "после загрузки они заменятся автоматически. Это займёт около минуты."
)
NOTICE_BUTTON = "Обновить фото"
NOTICE_CALLBACK = "user:profile_edit:photo"
NOTICES_TABLE = "PhotoQualityNotices"


def _jpeg_size(data: bytes) -> tuple[int, int] | None:
    if data[:2] != b"\xff\xd8":
        return None
    i = 2
    size = len(data)
    while i + 3 < size:
        if data[i] != 0xFF:
            i += 1
            continue
        marker = data[i + 1]
        i += 2
        if marker == 0x00 or marker == 0xFF:
            continue
        if marker in (0xD8, 0xD9) or 0xD0 <= marker <= 0xD7:
            continue
        if i + 2 > size:
            return None
        segment = int.from_bytes(data[i:i + 2], "big")
        if segment < 2:
            return None
        if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):
            # SOF: precision(1), height(2), width(2)
            if i + 7 > size:
                return None
            height = int.from_bytes(data[i + 3:i + 5], "big")
            width = int.from_bytes(data[i + 5:i + 7], "big")
            return width, height
        i += segment
    return None


def _png_size(data: bytes) -> tuple[int, int] | None:
    if data[:8] != b"\x89PNG\r\n\x1a\n" or data[12:16] != b"IHDR":
        return None
    if len(data) < 24:
        return None
    width = int.from_bytes(data[16:20], "big")
    height = int.from_bytes(data[20:24], "big")
    return width, height


def image_size(path: str) -> tuple[int, int] | None:
    """Возвращает (width, height) без внешних зависимостей."""
    try:
        with open(path, "rb") as file:
            head = file.read(64 * 1024)
    except OSError:
        return None
    if head[:2] == b"\xff\xd8":
        return _jpeg_size(head)
    if head[:8] == b"\x89PNG\r\n\x1a\n":
        return _png_size(head)
    return None


def is_low_res(width: int, height: int, threshold: int) -> bool:
    return max(width, height) < threshold


def resolve_path(path: str) -> str:
    if os.path.isabs(path):
        return path
    base = os.environ.get("BASE_PATH") or ""
    if not base:
        return path
    return os.path.normpath(os.path.join(base, path))


def load_current_media() -> list[tuple[int, str]]:
    """Медиа, относящиеся к текущей версии анкеты."""
    query = text(
        """
        SELECT m.user_id, m.path
        FROM "Media" m
        JOIN "Users" u ON u.user_id = m.user_id
        WHERE m.profile_version = u.profile_version
        """
    )
    with Store.engine.connect() as connection:
        return [(row[0], row[1]) for row in connection.execute(query)]


def collect_affected(threshold: int):
    rows = load_current_media()
    images = 0
    unreadable = 0
    affected: dict[int, list[tuple[int, int]]] = {}
    sizes: Counter = Counter()

    for user_id, path in rows:
        if os.path.splitext(path)[1].lower() not in IMAGE_EXTENSIONS:
            continue
        images += 1
        size = image_size(resolve_path(path))
        if size is None:
            unreadable += 1
            continue
        width, height = size
        if not is_low_res(width, height, threshold):
            continue
        sizes[f"{width}x{height}"] += 1
        affected.setdefault(user_id, []).append(size)

    return {
        "current_media": len(rows),
        "images": images,
        "unreadable": unreadable,
        "affected": affected,
        "sizes": sizes,
    }


def ensure_notices_table() -> None:
    with Store.engine.begin() as connection:
        connection.execute(
            text(
                f"""
                CREATE TABLE IF NOT EXISTS "{NOTICES_TABLE}" (
                    user_id BIGINT PRIMARY KEY,
                    notified_at TIMESTAMP NOT NULL DEFAULT now()
                )
                """
            )
        )


def already_notified() -> set[int]:
    with Store.engine.connect() as connection:
        return {
            row[0]
            for row in connection.execute(
                text(f'SELECT user_id FROM "{NOTICES_TABLE}"')
            )
        }


def mark_notified(user_id: int) -> None:
    with Store.engine.begin() as connection:
        connection.execute(
            text(
                f'INSERT INTO "{NOTICES_TABLE}" (user_id) VALUES (:user_id) '
                "ON CONFLICT DO NOTHING"
            ),
            {"user_id": user_id},
        )


async def send_notices(user_ids: list[int]) -> dict:
    from aiogram import Bot
    from aiogram.exceptions import (
        TelegramForbiddenError,
        TelegramRetryAfter,
    )
    from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

    keyboard = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text=NOTICE_BUTTON, callback_data=NOTICE_CALLBACK)]
        ]
    )
    stats = {"sent": 0, "blocked": 0, "failed": 0, "failed_user_ids": []}
    bot = Bot(token=BOT_TOKEN)
    try:
        for user_id in user_ids:
            try:
                await bot.send_message(
                    chat_id=user_id,
                    text=NOTICE_TEXT,
                    reply_markup=keyboard,
                )
            except TelegramForbiddenError:
                stats["blocked"] += 1
                mark_notified(user_id)
            except TelegramRetryAfter as exc:
                await asyncio.sleep(exc.retry_after + 1)
                try:
                    await bot.send_message(
                        chat_id=user_id,
                        text=NOTICE_TEXT,
                        reply_markup=keyboard,
                    )
                except Exception:
                    stats["failed"] += 1
                    stats["failed_user_ids"].append(user_id)
                else:
                    stats["sent"] += 1
                    mark_notified(user_id)
            except Exception:
                stats["failed"] += 1
                stats["failed_user_ids"].append(user_id)
            else:
                stats["sent"] += 1
                mark_notified(user_id)
            await asyncio.sleep(0.05)
    finally:
        await bot.session.close()
    return stats


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=("audit", "send"), default="audit")
    parser.add_argument("--threshold", type=int, default=DEFAULT_THRESHOLD)
    parser.add_argument(
        "--report", type=Path,
        default=Path(APP_DIR) / "log" / "photo_quality_notify_report.json",
        help="JSON-отчёт отправки; повтор команды выбирает только неуведомлённых",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=0,
        help="максимум пользователей в режиме send (0 — все)",
    )
    args = parser.parse_args()

    if args.threshold <= 0:
        parser.error("--threshold должен быть больше нуля")
    if args.limit < 0:
        parser.error("--limit не может быть отрицательным")

    report = collect_affected(args.threshold)
    affected = report["affected"]
    print(f"mode={args.mode} threshold={args.threshold}")
    print(f"current_media={report['current_media']}")
    print(f"images={report['images']} unreadable={report['unreadable']}")
    print(f"lowres_images={sum(len(v) for v in affected.values())}")
    print(f"affected_users={len(affected)}")
    print(f"size_distribution={dict(report['sizes'].most_common(10))}")

    if args.mode == "audit":
        return 0

    ensure_notices_table()
    done = already_notified()
    pending = sorted(user_id for user_id in affected if user_id not in done)
    if args.limit:
        pending = pending[: args.limit]
    print(f"already_notified={len(done)} pending={len(pending)}")

    stats = asyncio.run(send_notices(pending))
    print(
        "sent={sent} blocked={blocked} failed={failed}".format(**stats)
    )
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(
        json.dumps({"threshold": args.threshold, "pending": pending, **stats}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(f"report={args.report}")
    # Failed recipients are deliberately not marked, so a rerun retries them.
    return 1 if stats["failed"] else 0


if __name__ == "__main__":
    sys.exit(main())
