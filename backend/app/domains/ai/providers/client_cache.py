"""Per-process LRU of provider clients built from organization keys (1.1.0, R11-07).

Entries are keyed by ``(organization_id, provider, credential_id, credential version)``; the
size and TTL come from ``PROVIDER_CLIENT_CACHE_MAX_SIZE`` and
``PROVIDER_CLIENT_CACHE_TTL_SECONDS``. The credential id is part of the key because a new
credential starts again at version 1 after a revoke: keyed by version alone, the client built
from the revoked key would answer for the new one. Putting an entry drops every other entry of
the same organization and provider (older versions and other credentials), and a rotate,
revoke, or auth failure drops the organization's entries for the provider. The decrypted key
exists only inside the client objects held here.
"""

from __future__ import annotations

import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from prometheus_client import Gauge

from app.core.config import settings
from app.core.metrics import registry

PROVIDER_CLIENT_CACHE_SIZE = Gauge(
    "rudix_provider_client_cache_size",
    "Provider clients built from organization keys held by this process",
    registry=registry,
    multiprocess_mode="livesum",
)

# (organization_id, provider, credential_id, credential version)
ClientKey = tuple[UUID, str, UUID, int]


@dataclass(frozen=True)
class OrgProviderClients:
    """The chat and embedding adapters built from one organization key (embedding is None
    for providers without embeddings)."""

    chat: Any
    embedding: Any | None


class ProviderClientCache:
    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._entries: OrderedDict[ClientKey, tuple[float, OrgProviderClients]] = OrderedDict()
        self._lock = threading.Lock()

    def __len__(self) -> int:
        return len(self._entries)

    def _publish(self) -> None:
        PROVIDER_CLIENT_CACHE_SIZE.set(len(self._entries))

    def get(self, key: ClientKey) -> OrgProviderClients | None:
        with self._lock:
            entry = self._entries.get(key)
            if entry is None:
                return None
            created, clients = entry
            if self._clock() - created > settings.provider_client_cache_ttl_seconds:
                del self._entries[key]
                self._publish()
                return None
            self._entries.move_to_end(key)
            return clients

    def put(self, key: ClientKey, clients: OrgProviderClients) -> None:
        organization_id, provider, _, _ = key
        with self._lock:
            for stale in [
                k for k in self._entries if k[:2] == (organization_id, provider) and k != key
            ]:
                del self._entries[stale]
            self._entries[key] = (self._clock(), clients)
            self._entries.move_to_end(key)
            while len(self._entries) > settings.provider_client_cache_max_size:
                self._entries.popitem(last=False)
            self._publish()

    def drop(self, organization_id: UUID, provider: str | None = None) -> int:
        """Drop the organization's clients (for one provider, or all); returns the count."""
        with self._lock:
            doomed = [
                k
                for k in self._entries
                if k[0] == organization_id and (provider is None or k[1] == provider)
            ]
            for key in doomed:
                del self._entries[key]
            self._publish()
            return len(doomed)

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()
            self._publish()
