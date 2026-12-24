"""Reuse of an identical graph extraction request (``GRAPH_EXTRACTION_CACHE_ENABLED``).

A reprocessed document sends most of its batches again unchanged. With the switch on, the
model's (valid) JSON of a batch is kept for ``GRAPH_EXTRACTION_CACHE_TTL_SECONDS`` and used
instead of a new call when everything the model saw is the same: provider, model,
instructions, chunk indexes and texts, and (relations) the known entity names. Only the
random boundary token differs.

The cache is scoped to the organization (``app.core.cache.OrgScope``), so no organization can
read another's extraction, and keys are hashes. Values are derived from document text, which
is why the switch is off by default. A cache failure is a miss.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass
from hashlib import sha256
from typing import Any

from pydantic import TypeAdapter

from app.core.cache import OrgScope, cache_available
from app.core.cache_batch import read_many, write_many
from app.core.config import settings
from app.core.metrics_tokens import record_graph_extraction_cache
from app.core.token_profile import token_flag
from app.domains.graph.services.extraction_routing import ExtractionRoute

NAMESPACE_GRAPH_EXTRACTION = "graph_extraction"
_ADAPTER: TypeAdapter[str] = TypeAdapter(str)


@dataclass(frozen=True)
class CacheSlot:
    """Where one batch's output is kept; ``version`` is the organization's cache version at
    the lookup, so an invalidation in between orphans a late write."""

    organization_id: str
    key: str
    version: int


def _key(route: ExtractionRoute, instructions: str, material: Any) -> str:
    text = json.dumps(
        [route.aux.provider_key, route.model or route.aux.model_name, instructions, material],
        ensure_ascii=False,
    )
    return sha256(text.encode("utf-8")).hexdigest()


async def lookup(
    organization_id: str,
    *,
    route: ExtractionRoute,
    instructions: str,
    chunks: Sequence[tuple[int, str]],
    names: Sequence[Sequence[str]] = (),
) -> tuple[CacheSlot | None, str | None]:
    """``(slot, cached output)``; no slot when the cache is off or cannot be used."""
    if (
        not organization_id
        or not token_flag("graph_extraction_cache_enabled")
        or not cache_available()
    ):
        return None, None
    key = _key(route, instructions, [[list(chunk) for chunk in chunks], [list(n) for n in names]])
    version, hits = await read_many(
        scope=OrgScope(organization_id),
        namespace=NAMESPACE_GRAPH_EXTRACTION,
        key_ids=[key],
        adapter=_ADAPTER,
    )
    if version is None:
        return None, None
    cached = hits.get(key)
    record_graph_extraction_cache("hit" if cached is not None else "miss")
    return CacheSlot(organization_id, key, version), cached


async def store(slot: CacheSlot | None, output: str) -> None:
    """Keep a validated output."""
    if slot is None:
        return
    await write_many(
        scope=OrgScope(slot.organization_id),
        version=slot.version,
        namespace=NAMESPACE_GRAPH_EXTRACTION,
        values={slot.key: output},
        ttl=settings.graph_extraction_cache_ttl_seconds,
        adapter=_ADAPTER,
    )
