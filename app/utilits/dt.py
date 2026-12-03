from datetime import datetime, timezone


def utc_now() -> datetime:
    """Наивное UTC-время в том же формате, в котором даты хранятся в SQLite.

    Заменяет устаревшее datetime.utcnow(), не меняя формат дат в базе.
    """
    return datetime.now(timezone.utc).replace(tzinfo=None)
