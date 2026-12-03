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


def _scope_id(organization_id: UUID | str, document_id: UUID | str) -> str:
    return f"{organization_id}:{document_id}"


async def document_graph_version(
    organization_id: UUID | str, document_id: UUID | str
) -> int | None:
    """The document's graph version, or ``None`` when Redis or the cache is unavailable."""
    client = redis_module.redis_client
    if client is None or not settings.cache_enabled:
        return None
    try:
        return await cache._current_version(
            client, VERSION_KIND, _scope_id(organization_id, document_id)
        )
    except Exception as exc:
        cache.record_error(VERSION_KIND, "version", exc)
        return None


async def _bump(client: Any, key: str) -> bool:
    try:
        await cache._call(client.set(key, cache.now_ms(), nx=True))
        await cache._call(client.incr(key))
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
