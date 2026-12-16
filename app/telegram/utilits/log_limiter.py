"""Ограничение частоты повторных предупреждений в логах."""

import time
import threading
from collections import OrderedDict

_LAST_SENT: OrderedDict[str, tuple[float, float]] = OrderedDict()
_DEFAULT_INTERVAL = 60.0
_MAX_KEYS = 1024
_LOCK = threading.Lock()


def warn_limited(logger, key: str, message: str, interval: float = _DEFAULT_INTERVAL) -> None:
    now = time.monotonic()
    with _LOCK:
        expired = [name for name, (_, expires) in _LAST_SENT.items() if expires <= now]
        for name in expired:
            del _LAST_SENT[name]
        item = _LAST_SENT.get(key)
        if item is not None and now - item[0] < interval:
            return
        _LAST_SENT[key] = (now, now + max(0, interval))
        _LAST_SENT.move_to_end(key)
        while len(_LAST_SENT) > _MAX_KEYS:
            _LAST_SENT.popitem(last=False)
    logger.warning(message)
