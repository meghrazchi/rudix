"""Hit-time access re-check of the retrieval and answer caches (1.2.0, R12-08).

The permission fingerprint is computed once per run, before retrieval. A grant or revoke
that lands while a run is in flight (it changes no document marker) can therefore store
results under a fingerprint that no longer describes them, and a revoke inside the TTL leaves
a cached result its principal may no longer cite. Every hit is re-checked against the
principal's current ``cite`` access (``filter_chunks_by_cite_access``) before it is served:
when any cached chunk or citation would be dropped, the hit becomes a miss, counted as
``rudix_chat_result_cache_total{result="stale_access"}``.
"""

from __future__ import annotations

from collections.abc import Sequence

from sqlalchemy.ext.asyncio import AsyncSession

from app.application.chat.citation_access import ChunkWithDocument, filter_chunks_by_cite_access
from app.application.chat.pipeline.context import ChatContext
from app.core.logging import log_query_event
from app.core.metrics import record_chat_result_cache


async def still_citable(
    ctx: ChatContext,
    db_session: AsyncSession,
    *,
    cache: str,
    items: Sequence[ChunkWithDocument],
) -> bool:
    """True when the principal may still cite every cached item; counts a stale hit."""
    req = ctx.request
    citable = await filter_chunks_by_cite_access(
        db_session,
        principal=req.principal,
        organization_id=req.organization_id,
        user_id=req.user_id,
        user_roles=req.user_roles,
        chunks=items,
    )
    if len(citable) == len(items):
        return True
    record_chat_result_cache(cache, "stale_access")
    log_query_event(
        event="query.result_cache.stale_access",
        organization_id=str(req.organization_id),
        user_id=str(req.user_id),
        cache=cache,
        dropped_count=len(items) - len(citable),
    )
    return False
