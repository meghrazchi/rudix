"""Retrieval result cache of the retrieve stage (1.2.0, R12-08).

Caches the access-filtered chunks of one retrieval (vector, and keyword when hybrid is on)
under the organization scope, namespace ``chat_retrieval``, for
``CHAT_RETRIEVAL_CACHE_TTL_SECONDS`` (short by default). The key (``cache_keys``) carries the
permission fingerprint, the index generation, the settings digest, the normalized retrieval
queries, and the retrieval options, so a hit is only served to a principal with the same
access over the same document versions and index. A hit skips the query embeddings and the
vector and keyword searches; freshness, table, and OCR adjustments still run on the chunks.
A hit is re-checked against the principal's current cite access first (``cache_access``):
a cached chunk the principal may no longer cite turns the hit into a miss.

Runs with graph retrieval enabled are not cached (the graph context is not stored), nor are
runs where a retrieval branch failed or timed out (partial results). Any cache failure is a
miss.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final
from uuid import UUID

from pydantic import BaseModel, TypeAdapter
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.chat.pipeline.cache_access import still_citable
from app.application.chat.pipeline.cache_keys import (
    ensure_fingerprint,
    index_generation,
    record_cache_failure,
    retrieval_key,
    settings_digest,
    sha256,
)
from app.application.chat.pipeline.context import ChatContext
from app.core.cache import OrgScope, cache_available
from app.core.cache_batch import read_many, write_many
from app.core.config import settings
from app.core.metrics import record_chat_result_cache
from app.domains.chat.services.retrieved_chunk import RetrievedChunk

NAMESPACE_RETRIEVAL: Final = "chat_retrieval"


class CachedRetrieval(BaseModel):
    chunks: list[RetrievedChunk]
    embedding_model: str | None = None
    hybrid_retrieval_enabled: bool = False
    hybrid_vector_hit_count: int = 0
    hybrid_keyword_hit_count: int = 0
    hybrid_exact_match_tokens: list[str] = []


_ADAPTER: Final = TypeAdapter(CachedRetrieval)


@dataclass(frozen=True)
class RetrievalCacheSlot:
    version: int
    key: str


async def lookup_retrieval(
    ctx: ChatContext,
    db_session: AsyncSession,
    *,
    hybrid: bool,
    narrowed_ids: list[UUID] | None = None,
) -> RetrievalCacheSlot | None:
    """Apply a cached retrieval and return ``None``, or return the slot to store into.

    ``None`` is also returned when the cache does not apply (``ctx.cache.retrieval_hit``
    tells the two apart).
    """
    ret = ctx.retrieval
    if not settings.chat_retrieval_cache_enabled or ret.graph_enabled or not cache_available():
        return None
    try:
        return await _lookup(ctx, db_session, hybrid=hybrid, narrowed_ids=narrowed_ids)
    except Exception as exc:
        # A cache failure is a miss: retrieval runs as usual and nothing is stored.
        ctx.cache.retrieval_hit = False
        record_cache_failure(ctx, "retrieval", exc)
        return None


async def _lookup(
    ctx: ChatContext,
    db_session: AsyncSession,
    *,
    hybrid: bool,
    narrowed_ids: list[UUID] | None,
) -> RetrievalCacheSlot | None:
    ret = ctx.retrieval
    fingerprint = await ensure_fingerprint(ctx, db_session)
    if fingerprint is None:
        record_chat_result_cache("retrieval", "skipped")
        return None
    route = ctx.config.route_result
    key = retrieval_key(
        fingerprint=fingerprint,
        generation=await index_generation(ctx),
        digest=settings_digest(ctx),
        queries=list(ret.retrieval_queries),
        options={
            "top_k": ret.retrieval_top_k,
            "hybrid": hybrid,
            "route": route.method if route is not None else None,
            "language": ctx.config.detected_language,
            # R12-10: the documents the question filters kept (None: the whole scope).
            "narrowed": sha256(",".join(sorted(map(str, narrowed_ids))))
            if narrowed_ids is not None
            else None,
        },
    )
    scope = OrgScope(ctx.request.organization_id)
    version, hits = await read_many(
        scope=scope, namespace=NAMESPACE_RETRIEVAL, key_ids=[key], adapter=_ADAPTER
    )
    if version is None:
        return None
    cached = hits.get(key)
    if cached is None:
        record_chat_result_cache("retrieval", "miss")
        return RetrievalCacheSlot(version=version, key=key)
    if not await still_citable(ctx, db_session, cache="retrieval", items=cached.chunks):
        # Access changed since the value was stored: retrieve again and refresh the slot.
        return RetrievalCacheSlot(version=version, key=key)
    record_chat_result_cache("retrieval", "hit")
    ret.retrieved_chunks = list(cached.chunks)
    ret.embedding_model = cached.embedding_model or ret.embedding_model
    ret.hybrid_retrieval_enabled = cached.hybrid_retrieval_enabled
    ret.hybrid_vector_hit_count = cached.hybrid_vector_hit_count
    ret.hybrid_keyword_hit_count = cached.hybrid_keyword_hit_count
    ret.hybrid_exact_match_tokens = list(cached.hybrid_exact_match_tokens)
    ctx.cache.retrieval_hit = True
    return None


def _complete(ctx: ChatContext) -> bool:
    result = ctx.retrieval.parallel_result
    return result is not None and all(
        record.succeeded or record.skipped for record in result.branch_records
    )


async def store_retrieval(ctx: ChatContext, slot: RetrievalCacheSlot) -> None:
    """Store the retrieval of this run when every branch completed; never raises."""
    try:
        await _store(ctx, slot)
    except Exception as exc:
        record_cache_failure(ctx, "retrieval", exc)


async def _store(ctx: ChatContext, slot: RetrievalCacheSlot) -> None:
    if not _complete(ctx):
        record_chat_result_cache("retrieval", "not_cacheable")
        return
    ret = ctx.retrieval
    await write_many(
        scope=OrgScope(ctx.request.organization_id),
        version=slot.version,
        namespace=NAMESPACE_RETRIEVAL,
        values={
            slot.key: CachedRetrieval(
                chunks=list(ret.retrieved_chunks),
                embedding_model=ret.embedding_model,
                hybrid_retrieval_enabled=ret.hybrid_retrieval_enabled,
                hybrid_vector_hit_count=ret.hybrid_vector_hit_count,
                hybrid_keyword_hit_count=ret.hybrid_keyword_hit_count,
                hybrid_exact_match_tokens=list(ret.hybrid_exact_match_tokens),
            )
        },
        ttl=settings.chat_retrieval_cache_ttl_seconds,
        adapter=_ADAPTER,
    )
    record_chat_result_cache("retrieval", "stored")
