"""Short-lived memory of an adapter, kept apart per connection.

One adapter object serves every organization, so a plain dict on it could hand one customer's
text to another one. ``ScopedMemory`` takes the connection from the credential the sync engine
passes in (``connection_scope``) and refuses to work without it. It is the only mutable state an
adapter may keep: ``tests/test_connector_registry_contract.py`` checks every connector.

An entry can disappear at any time (age, size, restart, another worker), so an adapter must be
able to read the value again. Text stays in memory only, never in a sync cursor.
"""

from __future__ import annotations

import time
from collections import OrderedDict
from collections.abc import Callable, Hashable
from typing import Any


class ScopedMemory[T]:
    def __init__(
        self,
        *,
        max_entries: int = 1000,
        ttl_seconds: float = 900,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._entries: OrderedDict[tuple[str, Hashable], tuple[float, T]] = OrderedDict()
        self._max_entries = max_entries
        self._ttl = ttl_seconds
        self._clock = clock

    @staticmethod
    def _key(credential: dict[str, Any], key: Hashable) -> tuple[str, Hashable]:
        scope = credential.get("connection_scope")
        if not isinstance(scope, str) or not scope:
            raise ValueError("the credential does not say which connection it belongs to")
        return scope, key

    def get(self, credential: dict[str, Any], key: Hashable) -> T | None:
        full_key = self._key(credential, key)
        entry = self._entries.get(full_key)
        if entry is None:
            return None
        if entry[0] <= self._clock():
            del self._entries[full_key]
            return None
        return entry[1]

    def put(self, credential: dict[str, Any], key: Hashable, value: T) -> None:
        full_key = self._key(credential, key)
        self._entries.pop(full_key, None)
        self._entries[full_key] = (self._clock() + self._ttl, value)
        while len(self._entries) > self._max_entries:
            self._entries.popitem(last=False)

    def pop(self, credential: dict[str, Any], key: Hashable) -> T | None:
        value = self.get(credential, key)
        self._entries.pop(self._key(credential, key), None)
        return value
