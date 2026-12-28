"""Search again when replaced files took the places of the vector search.

A file with yearly versions fills the whole result with old ones: they are nearly the same
text. The freshness rules drop them afterwards, and what is left is too little, or nothing, in
which case the old files used to come back with a warning although the current one exists.

When fewer than the final number of passages survive the rules, one more vector search runs
with the same vector (no model call) and without the files the rules exclude. Its chunks pass
the same checks as the first ones: organization and scope filter, active chunk, assistant
restriction, citation access. When every hit was replaced, a new one must come from the file
that replaced one of them, or be nearly as close as the best old one; else the old ones stay
with their warning, because the topic has no current file.

The usual question needs no second search and costs nothing. A failure keeps the first result.
"""

from __future__ import annotations

import asyncio
from dataclasses import replace
from datetime import date
from uuid import UUID

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.chat.citation_access import filter_chunks_by_cite_access
from app.application.chat.pipeline.context import ChatContext
from app.application.chat.pipeline.request_helpers import _get_qdrant_client
from app.application.chat.pipeline.stages._embedding import build_query_embedder
from app.application.chat.pipeline.stages._evidence import apply_freshness, freshness_rules
from app.application.chat.pipeline.stages._retrieval_quality import hybrid_weights
from app.core.config import settings
from app.core.logging import log_query_event
from app.domains.chat.services.retrieved_chunk import RetrievedChunk, _to_retrieved_chunk
from app.domains.chat.services.source_freshness_service import (
    EXCLUDED_BY_DEFAULT,
    DocumentTrustData,
)
from app.domains.documents.services.ai_restriction import excluded_from_search, search_exclusions
from app.models.document import Document

# Ids sent with the search filter; the files of the first search always count.
MAX_REPLACED_FILES = 1000
# A new passage takes the place of replaced ones only when it is about the same thing.
MIN_SHARE_OF_BEST_SCORE = 0.8

_TRUST_COLUMNS = (
    Document.id,
    Document.trust_status,
    Document.quality_state,
    Document.review_status,
    Document.review_owner_id,
    Document.review_due_date,
    Document.expiry_date,
    Document.version_label,
    Document.review_date,
    Document.effective_date,
    Document.stale_after_days,
    Document.superseded_by_document_id,
    Document.trust_level,
)


async def _replaced_files(
    ctx: ChatContext, session: AsyncSession
) -> tuple[set[str], dict[str, DocumentTrustData]]:
    """Ids of the files in the run's scope that the freshness rules exclude, and their data."""
    statuses = sorted({*EXCLUDED_BY_DEFAULT, "expired"})
    statement = select(*_TRUST_COLUMNS).where(
        Document.organization_id == ctx.request.organization_id,
        Document.status == "indexed",
        or_(
            Document.trust_status.in_(statuses),
            Document.quality_state.in_(statuses),
            Document.review_status.in_(statuses),
            Document.expiry_date < date.today(),
        ),
    )
    scope = ctx.retrieval.search_document_ids
    if scope is not None:
        statement = statement.where(Document.id.in_(scope))
    rows = await session.execute(statement.order_by(Document.id).limit(MAX_REPLACED_FILES))
    trust_map = ctx.deps.source_freshness_service.build_trust_map(rows.all())  # type: ignore[arg-type]
    trust_map |= ctx.retrieval.freshness_trust_map
    return _excluded(ctx, trust_map), trust_map


def _successors(found: list[RetrievedChunk], trust_map: dict[str, DocumentTrustData]) -> set[str]:
    """The files that replaced the found ones, over several versions."""
    successors: set[str] = set()
    pending = {str(chunk.document_id) for chunk in found}
    while pending:
        trust = trust_map.get(pending.pop())
        if trust is None or trust.superseded_by_document_id is None:
            continue
        successor = str(trust.superseded_by_document_id)
        if successor not in successors:
            successors.add(successor)
            pending.add(successor)
    return successors


def _excluded(ctx: ChatContext, trust_map: dict[str, DocumentTrustData]) -> set[str]:
    rules = freshness_rules(ctx)
    result = ctx.deps.source_freshness_service.filter_excluded(
        chunk_document_ids=list(trust_map),
        trust_map=trust_map,
        exclude_deprecated=rules.exclude_deprecated,
        exclude_expired=rules.exclude_expired,
        org_stale_threshold_days=rules.stale_threshold_days,
    )
    return set(result.excluded_document_ids)


async def _search(ctx: ChatContext, replaced: set[str]) -> list[RetrievedChunk]:
    ret = ctx.retrieval
    records = ret.parallel_result.query_records if ret.parallel_result is not None else []
    vector = records[0].query_vector if records else None
    if vector is None:
        # A cached retrieval keeps no vector; the embedding cache has it.
        vector, _tokens = await build_query_embedder(ctx)(ret.retrieval_queries[0])
    with excluded_from_search(tuple(sorted({*replaced, *search_exclusions()}))):
        candidates = await ctx.deps.query_retrieval_service.aretrieve_candidates(
            query_vector=vector,
            organization_id=ctx.request.organization_id,
            document_ids=ret.search_document_ids,
            initial_top_k=ret.retrieval_top_k,
            qdrant_client=_get_qdrant_client(),
            index_versions=settings.active_index_versions,
        )
    return [_to_retrieved_chunk(candidate) for candidate in candidates]


async def _allowed(
    ctx: ChatContext, session: AsyncSession, chunks: list[RetrievedChunk]
) -> list[RetrievedChunk]:
    req = ctx.request
    active = await ctx.deps.source_provenance_service.filter_active_chunks(
        session, organization_id=req.organization_id, chunks=chunks
    )
    return await filter_chunks_by_cite_access(
        session,
        principal=req.principal,
        organization_id=req.organization_id,
        user_id=req.user_id,
        user_roles=req.user_roles,
        chunks=active,
    )


def _new_chunks(
    ctx: ChatContext,
    found: list[RetrievedChunk],
    more: list[RetrievedChunk],
    successors: set[str],
) -> list[RetrievedChunk]:
    """The chunks of the second search worth adding, on the score scale of the first."""
    known: set[UUID] = {chunk.chunk_id for chunk in found}
    new = [chunk for chunk in more if chunk.chunk_id not in known]
    if ctx.retrieval.freshness_all_excluded_fallback:
        floor = MIN_SHARE_OF_BEST_SCORE * max(chunk.similarity_score for chunk in found)
        # The files that replaced the found ones always count, and so does what is nearer.
        replacing = [c.similarity_score for c in new if str(c.document_id) in successors]
        floor = min(floor, *replacing) if replacing else floor
        new = [chunk for chunk in new if chunk.similarity_score >= floor]
    if all(chunk.hybrid_score is None for chunk in found):
        return new
    weight, _boost = hybrid_weights(ctx)
    return [
        replace(chunk, hybrid_score=weight / (settings.hybrid_retrieval_rrf_k + rank))
        for rank, chunk in enumerate(new, start=1)
    ]


async def search_past_replaced_files(ctx: ChatContext, found: list[RetrievedChunk]) -> None:
    """Fill up ``ret.retrieved_chunks``; ``found`` are the chunks before the freshness rules."""
    ret = ctx.retrieval
    too_few = ret.freshness_all_excluded_fallback or len(ret.retrieved_chunks) < ret.final_top_k
    if not (ret.freshness_excluded_count and too_few):
        return
    try:
        async with asyncio.timeout(settings.retrieval_parallel_timeout_ms / 1000):
            async with ctx.sessions.short() as session:
                replaced, trust_map = await _replaced_files(ctx, session)
            more = await _search(ctx, replaced)
            async with ctx.sessions.short() as session:
                allowed = await _allowed(ctx, session, more)
            new = _new_chunks(ctx, found, allowed, _successors(found, trust_map))
    except Exception as exc:
        log_query_event(
            event="query.retrieval.replaced_files_search_failed",
            organization_id=str(ctx.request.organization_id),
            user_id=str(ctx.request.user_id),
            job_id=ctx.job_id,
            error=exc.__class__.__name__,
        )
        return
    if not new:
        return
    # Once more over both results: the rules, the warning, and the scores of the new files.
    ret.retrieved_chunks = [*found, *new]
    ret.freshness_boosted_count = 0
    async with ctx.sessions.short() as session:
        await apply_freshness(ctx, session)
    log_query_event(
        event="query.retrieval.searched_past_replaced_files",
        organization_id=str(ctx.request.organization_id),
        user_id=str(ctx.request.user_id),
        job_id=ctx.job_id,
        replaced_count=len(replaced),
        added_count=len(new),
    )
