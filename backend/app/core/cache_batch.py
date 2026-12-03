"""Many values of one namespace in one round trip (1.2.0, R12-03).

The same keys, versions, kill switch, and failure rules as ``app.core.cache.get_or_load``:
values live under the scope's current version, so a version bump orphans them, and any
Redis failure reads as a miss. ``read_many`` returns the version it read under;
``write_many`` writes under that version, so a slow writer can only write orphaned keys.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterable, Mapping
from typing import Any

from pydantic import TypeAdapter, ValidationError

from app.clients import redis_client as redis_module
from app.core import cache
from app.core.cache import CacheScope
from app.core.config import settings
from app.core.result_cache_bypass import namespace_bypassed


async def read_many[T](
    *,
    scope: CacheScope,
    namespace: str,
    key_ids: Iterable[str],
    adapter: TypeAdapter[T],
) -> tuple[int | None, dict[str, T]]:
    """``(version, hits)``; ``version`` is ``None`` when the cache cannot be used."""
    ids = list(dict.fromkeys(key_ids))
    if not settings.cache_enabled:
        cache.record_error(namespace, "disabled")
        return None, {}
    if namespace_bypassed(namespace):
        # R12-11: a cold evaluation run; ``None`` also makes the matching write a no-op.
        return None, {}
    client = redis_module.redis_client
    value_client = cache.value_redis_client()
    if client is None or value_client is None:
        cache.record_error(namespace, "unavailable")
        return None, {}
    try:
        version = await cache._current_version(client, scope.kind, scope.scope_id)
    except Exception as exc:
        cache.record_error(namespace, "version", exc)
        return None, {}
    if not ids:
        return version, {}
    keys = [cache.value_key(scope, version, namespace, key_id) for key_id in ids]
    try:
        raw_values: list[Any] = await cache._call(value_client.mget(keys))
    except Exception as exc:
        cache.record_error(namespace, "get", exc)
        return version, {}
    hits: dict[str, T] = {}
    for key_id, raw in zip(ids, raw_values, strict=True):
        if raw is None:
            cache.CACHE_MISSES_TOTAL.labels(namespace=namespace).inc()
            continue
        try:
            hits[key_id] = adapter.validate_json(raw)
        except ValidationError as exc:
            cache.record_error(namespace, "decode", exc)
            continue
        cache.CACHE_HITS_TOTAL.labels(namespace=namespace).inc()
    return version, hits


async def write_many[T](
    *,
    scope: CacheScope,
    version: int | None,
    namespace: str,
    values: Mapping[str, T],
    ttl: int,
    adapter: TypeAdapter[T],
) -> None:
    """Store ``values`` under ``version`` (no-op when ``None`` or empty); never raises."""
    value_client = cache.value_redis_client()
    if version is None or not values or value_client is None or namespace_bypassed(namespace):
        return

    async def put(key_id: str, value: T) -> None:
        key = cache.value_key(scope, version, namespace, key_id)
        await cache._call(value_client.set(key, adapter.dump_json(value).decode("utf-8"), ex=ttl))

    results = await asyncio.gather(
        *(put(key_id, value) for key_id, value in values.items()), return_exceptions=True
    )
    failure = next((result for result in results if isinstance(result, BaseException)), None)
    if failure is not None:
        cache.record_error(namespace, "set", failure)
