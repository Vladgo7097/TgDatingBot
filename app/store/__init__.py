"""Экспорт Store без побочных эффектов при импорте.

Инициализация БД выполняется явно: в main.py startup, в тестах — в conftest.
"""

from .models import *  # noqa: F401,F403


class _StoreProxy:
    _instance = None

    def _get(self):
        if self._instance is None:
            from .store import Store as RealStore

            self._instance = RealStore()
        return self._instance

    def __getattr__(self, name):
        return getattr(self._get(), name)

    def init_db(self) -> None:
        self._get().init_db()


Store = _StoreProxy()

__all__ = ["Store"] + [
    name for name in dir() if not name.startswith("_") and name != "_StoreProxy"
]
