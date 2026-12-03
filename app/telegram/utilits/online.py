"""Онлайн-счётчик на основе общих с PostgreSQL счётчиков активности."""

from datetime import timedelta

from store import Store
from utilits.dt import utc_now

ONLINE_WINDOW = timedelta(minutes=5)


def online_count() -> int:
    return Store.rate_limit.online_count(utc_now() - ONLINE_WINDOW)
