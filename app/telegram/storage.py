"""Персистентное хранилище FSM состояний в PostgreSQL."""

import asyncio
import json
import time
import hashlib
from collections import OrderedDict
from contextlib import asynccontextmanager
from copy import deepcopy
from typing import Any, Mapping

from aiogram.fsm.storage.base import BaseStorage, BaseEventIsolation, StorageKey
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool

from store import Store
from store.models import FsmStateTable
from telegram.utilits.audit import run_sync


class PostgresEventIsolation(BaseEventIsolation):
    """Serialize each FSM key across processes before aiogram loads raw_state.

    Locks use separate, unpooled connections so a waiting update cannot consume
    the data pool needed by the handler holding its lock. Acquisition never
    blocks a worker thread waiting for another handler.
    """

    def __init__(self, storage):
        self.storage = storage
        self.engine = create_engine(
            storage.engine.url, poolclass=NullPool,
            connect_args={"connect_timeout": 5, "options": "-c statement_timeout=5000"},
        )
        self._locks = {}

    def _try_lock(self, value):
        connection = self.engine.connect()
        try:
            if connection.scalar(text("SELECT pg_try_advisory_xact_lock(:key)"), {"key": value}):
                return connection
        except BaseException:
            connection.close()
            raise
        connection.close()
        return None

    @asynccontextmanager
    async def lock(self, key: StorageKey):
        storage_key = self.storage._storage_key(key)
        # Refcounts include waiters; remove idle locks without retaining users.
        lock, count = self._locks.get(storage_key, (asyncio.Lock(), 0))
        self._locks[storage_key] = (lock, count + 1)
        connection = None
        try:
            async with lock:
                value = int.from_bytes(hashlib.sha256(storage_key.encode()).digest()[:8], "big", signed=True)
                deadline = time.monotonic() + 60
                while connection is None:
                    acquisition = asyncio.create_task(asyncio.to_thread(self._try_lock, value))
                    cancelled = False
                    while True:
                        try:
                            connection = await asyncio.shield(acquisition)
                            break
                        except asyncio.CancelledError:
                            if acquisition.cancelled():
                                raise
                            cancelled = True
                    if cancelled:
                        raise asyncio.CancelledError
                    if connection is None:
                        if time.monotonic() >= deadline:
                            raise TimeoutError("FSM event lock timed out")
                        await asyncio.sleep(0.05)
                self.storage.invalidate(key)
                try:
                    yield
                finally:
                    self.storage.invalidate(key)
        finally:
            try:
                if connection is not None:
                    await run_sync(connection.close)
            finally:
                lock, count = self._locks[storage_key]
                if count == 1:
                    del self._locks[storage_key]
                else:
                    self._locks[storage_key] = (lock, count - 1)

    async def close(self):
        await run_sync(self.engine.dispose)


class PostgresStorage(BaseStorage):
    """FSM в Postgres + короткий in-memory кэш на время обработки одного апдейта."""

    _CACHE_TTL = 3.0
    _CACHE_MAX_SIZE = 1024

    def __init__(self, engine=None):
        self.engine = engine or Store.engine
        self._cache: OrderedDict[str, tuple[float, str | None, dict[str, Any]]] = OrderedDict()
        self._dirty_data: dict[str, dict[str, Any]] = {}

    def _cached(self, storage_key: str) -> tuple[str | None, dict[str, Any]] | None:
        item = self._cache.get(storage_key)
        if item and time.monotonic() - item[0] < self._CACHE_TTL:
            self._cache.move_to_end(storage_key)
            return item[1], deepcopy(item[2])
        self._cache.pop(storage_key, None)
        return None

    def _remember(self, storage_key, state, data):
        now = time.monotonic()
        expired = [key for key, item in self._cache.items() if now - item[0] >= self._CACHE_TTL]
        for key in expired:
            del self._cache[key]
        if state is None and not data:
            self._cache.pop(storage_key, None)
            return
        self._cache[storage_key] = (now, state, deepcopy(data))
        self._cache.move_to_end(storage_key)
        while len(self._cache) > self._CACHE_MAX_SIZE:
            self._cache.popitem(last=False)

    def invalidate(self, key):
        self._cache.pop(self._storage_key(key), None)

    def create_isolation(self):
        return PostgresEventIsolation(self)

    @staticmethod
    def _storage_key(key: StorageKey) -> str:
        return json.dumps(
            [
                key.bot_id,
                key.chat_id,
                key.user_id,
                key.thread_id,
                key.business_connection_id,
                key.destiny,
                key.is_guest,
            ],
            separators=(",", ":"),
        )

    @staticmethod
    def _state_value(state) -> str | None:
        if state is None:
            return None
        return getattr(state, "state", None) or str(state)

    def _get_row(self, storage_key: str) -> FsmStateTable | None:
        with Session(self.engine) as session:
            return session.query(FsmStateTable).filter(
                FsmStateTable.storage_key == storage_key
            ).first()

    def _read(self, storage_key: str) -> tuple[str | None, dict[str, Any]]:
        with Session(self.engine) as session:
            row = session.query(FsmStateTable).filter(
                FsmStateTable.storage_key == storage_key
            ).first()
            if not row:
                return None, {}
            try:
                data = json.loads(row.data_json) if row.data_json else {}
            except (ValueError, TypeError):
                data = {}
            return row.state, dict(data)

    def _write_state(self, storage_key: str, state: str | None) -> None:
        with Session(self.engine) as session:
            row = session.query(FsmStateTable).filter(
                FsmStateTable.storage_key == storage_key
            ).first()
            if not row:
                row = FsmStateTable(storage_key=storage_key, data_json="{}")
                session.add(row)
            row.state = state
            session.commit()

    def _write_state_and_data(
        self, storage_key: str, state: str | None, data: Mapping[str, Any]
    ) -> None:
        """Одна запись в БД на смену состояния: сразу и state, и данные."""
        encoded = json.dumps(dict(data), ensure_ascii=False, default=str)
        with Session(self.engine) as session:
            row = session.query(FsmStateTable).filter(
                FsmStateTable.storage_key == storage_key
            ).first()
            if not row:
                row = FsmStateTable(
                    storage_key=storage_key, state=state, data_json=encoded
                )
                session.add(row)
            else:
                row.state = state
                row.data_json = encoded
            session.commit()

    def _write_data(self, storage_key: str, data: Mapping[str, Any]) -> None:
        encoded = json.dumps(dict(data), ensure_ascii=False, default=str)
        with Session(self.engine) as session:
            row = session.query(FsmStateTable).filter(
                FsmStateTable.storage_key == storage_key
            ).first()
            if not row:
                row = FsmStateTable(storage_key=storage_key, state=None, data_json=encoded)
                session.add(row)
            else:
                row.data_json = encoded
            session.commit()

    async def set_state(self, key: StorageKey, state=None) -> None:
        storage_key = self._storage_key(key)
        value = self._state_value(state)
        current = self._cached(storage_key) or await run_sync(
            self._read, storage_key
        )
        payload = self._dirty_data.pop(storage_key, current[1])
        await run_sync(
            self._write_state_and_data, storage_key, value, payload
        )
        self._remember(storage_key, value, payload)

    async def get_state(self, key: StorageKey) -> str | None:
        storage_key = self._storage_key(key)
        cached = self._cached(storage_key)
        if cached is not None:
            return cached[0]
        state, data = await run_sync(self._read, storage_key)
        self._remember(storage_key, state, data)
        return state

    async def set_data(self, key: StorageKey, data: Mapping[str, Any]) -> None:
        storage_key = self._storage_key(key)
        payload = deepcopy(dict(data))
        cached = self._cached(storage_key)
        if cached is not None and cached[1] == payload:
            return  # aiogram вызывает set_data даже когда данные не изменились
        await run_sync(self._write_data, storage_key, payload)
        current_state = cached[0] if cached is not None else None
        if cached is None:
            row = await run_sync(self._read, storage_key)
            current_state = row[0]
        self._remember(storage_key, current_state, payload)

    async def flush(self, key: StorageKey) -> None:
        """Гарантированно записать отложенные данные в 끝це обработки апдейта."""
        return None

    async def get_data(self, key: StorageKey) -> dict[str, Any]:
        storage_key = self._storage_key(key)
        cached = self._cached(storage_key)
        if cached is not None:
            return cached[1]
        state, data = await run_sync(self._read, storage_key)
        self._remember(storage_key, state, data)
        return deepcopy(data)

    async def close(self) -> None:
        for storage_key, payload in list(self._dirty_data.items()):
            await run_sync(self._write_data, storage_key, payload)
        self._dirty_data.clear()
        self._cache.clear()
