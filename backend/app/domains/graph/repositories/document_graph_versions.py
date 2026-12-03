"""Per-document graph version (R14-07).

A counter per ``(organization, document)`` in the state Redis (``REDIS_URL``), next to the
application cache's version keys. The relation read cache puts the queried document's
version in its key; ``GraphRelationService.sync_document`` bumps the version of every
document whose relations it changed (both ends of an edge), and a document delete bumps the
document and the documents it was related to. A bump orphans every cached read of those
documents; nothing is deleted.

A missing key starts from the millisecond clock (as ``app.core.cache`` does), so an evicted
key cannot bring back a version that older cached values were written under. Redis errors
never raise: a read returns ``None`` (the caller skips the cache) and a failed bump is
counted; cached reads then live until their TTL (``GRAPH_RELATION_CACHE_TTL_SECONDS``).

Version keys expire after ``VERSION_TTL_SECONDS`` (set when a key is created, refreshed
by every bump), so keys of deleted or long-unread documents do not build up. That TTL is
far above the largest cache TTL, and a re-created key starts from the clock again, so an
expiry only ever costs a cache miss.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterable
from typing import Any
from uuid import UUID

from app.clients import redis_client as redis_module
from app.core import cache
from app.core.config import settings
from app.core.logging import get_logger

logger = get_logger("graph.repositories.document_graph_versions")

VERSION_KIND = "graph_document"
# Seven days; GRAPH_RELATION_CACHE_TTL_SECONDS is capped at one day.
VERSION_TTL_SECONDS = 7 * 86_400


def _scope_id(organization_id: UUID | str, document_id: UUID | str) -> str:
    return f"{organization_id}:{document_id}"


async def document_graph_version(
    organization_id: UUID | str, document_id: UUID | str
) -> int | None:
    """The document's graph version, or ``None`` when Redis or the cache is unavailable."""
    client = redis_module.redis_client
    if client is None or not settings.cache_enabled:
        return None
    key = cache.version_key(VERSION_KIND, _scope_id(organization_id, document_id))
    try:
        raw = await cache._call(client.get(key))
        if raw is not None:
            return int(raw)
        initial = cache.now_ms()
        if await cache._call(client.set(key, initial, ex=VERSION_TTL_SECONDS, nx=True)):
            return initial
        raw = await cache._call(client.get(key))
        return int(raw) if raw is not None else initial
    except Exception as exc:
        cache.record_error(VERSION_KIND, "version", exc)
        return None


async def _bump(client: Any, key: str) -> bool:
    try:
        await cache._call(client.set(key, cache.now_ms(), ex=VERSION_TTL_SECONDS, nx=True))
        await cache._call(client.incr(key))
        await cache._call(client.expire(key, VERSION_TTL_SECONDS))
    except Exception as exc:
        cache.CACHE_INVALIDATIONS_TOTAL.labels(scope=VERSION_KIND, result="error").inc()
        logger.warning("graph.document_version.bump_failed", error=exc.__class__.__name__)
        return False
    cache.CACHE_INVALIDATIONS_TOTAL.labels(scope=VERSION_KIND, result="ok").inc()
    return True


async def bump_document_graph_versions(
    organization_id: UUID | str, document_ids: Iterable[UUID | str]
) -> int:
    """Bump each document's graph version; returns how many bumps succeeded. Never raises."""
    ids = sorted({str(doc_id) for doc_id in document_ids if doc_id})
    if not ids:
        return 0
    client = redis_module.redis_client
    if client is None:
        cache.CACHE_INVALIDATIONS_TOTAL.labels(scope=VERSION_KIND, result="unavailable").inc()
        return 0
    keys = [cache.version_key(VERSION_KIND, _scope_id(organization_id, doc)) for doc in ids]
    results = await asyncio.gather(*(_bump(client, key) for key in keys))
    return sum(1 for ok in results if ok)
