"""Персистентное хранилище FSM состояний в PostgreSQL."""

import asyncio
import json
import time
from typing import Any, Mapping

from aiogram.fsm.storage.base import BaseStorage, StorageKey
from sqlalchemy.orm import Session

from store import Store
from store.models import FsmStateTable


class PostgresStorage(BaseStorage):
    """FSM в Postgres + короткий in-memory кэш на время обработки одного апдейта."""

    _CACHE_TTL = 3.0

    def __init__(self, engine=None):
        self.engine = engine or Store.engine
        self._cache: dict[str, tuple[float, str | None, dict[str, Any]]] = {}
        self._dirty_data: dict[str, dict[str, Any]] = {}

    def _cached(self, storage_key: str) -> tuple[str | None, dict[str, Any]] | None:
        item = self._cache.get(storage_key)
        if item and time.monotonic() - item[0] < self._CACHE_TTL:
            return item[1], dict(item[2])
        return None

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
        current = self._cached(storage_key) or await asyncio.to_thread(
            self._read, storage_key
        )
        payload = self._dirty_data.pop(storage_key, current[1])
        await asyncio.to_thread(
            self._write_state_and_data, storage_key, value, payload
        )
        self._cache[storage_key] = (time.monotonic(), value, dict(payload))

    async def get_state(self, key: StorageKey) -> str | None:
        storage_key = self._storage_key(key)
        cached = self._cached(storage_key)
        if cached is not None:
            return cached[0]
        state, data = await asyncio.to_thread(self._read, storage_key)
        self._cache[storage_key] = (time.monotonic(), state, dict(data))
        return state

    async def set_data(self, key: StorageKey, data: Mapping[str, Any]) -> None:
        storage_key = self._storage_key(key)
        payload = dict(data)
        cached = self._cached(storage_key)
        if cached is not None and cached[1] == payload:
            return  # aiogram вызывает set_data даже когда данные не изменились
        await asyncio.to_thread(self._write_data, storage_key, payload)
        current_state = cached[0] if cached is not None else None
        if cached is None:
            row = await asyncio.to_thread(self._read, storage_key)
            current_state = row[0]
        self._cache[storage_key] = (time.monotonic(), current_state, payload)

    async def flush(self, key: StorageKey) -> None:
        """Гарантированно записать отложенные данные в 끝це обработки апдейта."""
        return None

    async def get_data(self, key: StorageKey) -> dict[str, Any]:
        storage_key = self._storage_key(key)
        cached = self._cached(storage_key)
        if cached is not None:
            return cached[1]
        state, data = await asyncio.to_thread(self._read, storage_key)
        self._cache[storage_key] = (time.monotonic(), state, dict(data))
        return dict(data)

    async def close(self) -> None:
        for storage_key, payload in list(self._dirty_data.items()):
            await asyncio.to_thread(self._write_data, storage_key, payload)
        self._dirty_data.clear()
