"""Ограничение частоты повторных предупреждений в логах."""

import time

_LAST_SENT: dict[str, float] = {}
_DEFAULT_INTERVAL = 60.0


def warn_limited(logger, key: str, message: str, interval: float = _DEFAULT_INTERVAL) -> None:
    now = time.monotonic()
    last_sent = _LAST_SENT.get(key)
    if last_sent is not None and now - last_sent < interval:
        return
    _LAST_SENT[key] = now
    logger.warning(message)
