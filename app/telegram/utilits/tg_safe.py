"""Безопасные вызовы Telegram API с обработкой RetryAfter и сетевых сбоев."""

import asyncio
from typing import Any, Callable

from aiogram.exceptions import TelegramNetworkError, TelegramRetryAfter

import config

_MAX_RETRIES = 2


async def safe_send(method: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
    for attempt in range(_MAX_RETRIES + 1):
        try:
            return await method(*args, **kwargs)
        except TelegramRetryAfter as exc:
            if attempt >= _MAX_RETRIES:
                raise
            delay = getattr(exc, "retry_after", 1) + 0.1
            config.logger.warning(f"[telegram] RetryAfter {delay:.1f}s, попытка {attempt + 1}")
            await asyncio.sleep(delay)
        except TelegramNetworkError as exc:
            if attempt >= _MAX_RETRIES:
                raise
            config.logger.warning(f"[telegram] NetworkError: {exc}; повтор {attempt + 1}")
            await asyncio.sleep(1 + attempt)
