"""Related-document expansion after rerank (R14-09).

Runs when the answer goes ahead (not not-found), the organization-resolved graph flag
(``FEATURE_ENABLE_GRAPH_RAG`` through the stage gate) is on, the enterprise graph is
reachable, and the RAG profile sets ``graph_document_expansion``. Off by default.

1. Seeds: the first ``GRAPH_DOCUMENT_EXPANSION_SEED_DOCUMENTS`` distinct documents of the
   reranked context.
2. Relations: the permission-filtered, cached one-hop read of R14-07 for each seed, limited
   to the run's scope (``ctx.scope.document_ids``; ``None`` is the organization) intersected
   with the documents the principal may view (owners and admins: no limit), as the R14-08
   routes do, so unreadable related documents never take a slot of the per-seed cap.
3. Candidates: chunks of the related documents that retrieval already found (they passed
   every retrieval filter), else the best keyword matches for the question inside those
   documents, which then pass the same active-chunk and citation-level authorization as
   retrieval. Documents the freshness rules exclude are left out, and a candidate whose text
   matches a prompt-injection pattern is dropped (whatever ``CHAT_CONTEXT_INJECTION_ACTION``
   says: it was not part of the retrieved evidence).
4. Planning (``related_document_expansion.plan_expansion``): budget, order, successors.

A failure or an exhausted ``CHAT_STAGE_BUDGET_RELATED_EXPANSION_MS`` keeps the reranked
context and records the degradation; logs carry counts and the error class only.
"""

from __future__ import annotations

import asyncio
from time import perf_counter
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.application.chat.citation_access import filter_chunks_by_cite_access
from app.application.chat.permission_fingerprint import readable_document_ids
from app.application.chat.pipeline.context import ChatContext
from app.application.chat.pipeline.stages.policies import (
    record_stage_degradation,
    run_with_budget,
)
from app.core.config import settings
from app.core.logging import log_query_event
from app.domains.chat.schemas.related_sources import RelatedSourceRecord, RelatedSourcesRecord
from app.domains.chat.services.context_injection_scan import scan_retrieved_chunks
from app.domains.chat.services.related_document_expansion import (
    RELATED_RETRIEVAL_SOURCE,
    ExpansionLimits,
    ExpansionPlan,
    RelationHit,
    plan_expansion,
    related_document_order,
)
from app.domains.chat.services.retrieved_chunk import RetrievedChunk
from app.domains.rag_profiles.schemas.rag_profiles import RagProfileConfig

STAGE = "related_expansion"


def _profile(ctx: ChatContext) -> RagProfileConfig | None:
    rag_profile = ctx.config.rag_profile
    if rag_profile is None:
        return None
    return RagProfileConfig.model_validate(dict(rag_profile.config))


def expansion_enabled(ctx: ChatContext) -> RagProfileConfig | None:
    """The profile when the expansion should run, else ``None``."""
    ret = ctx.retrieval
    if ctx.generation.not_found or not ret.selected_chunks or not ret.graph_enabled:
        return None
    profile = _profile(ctx)
    if profile is None or not profile.graph_document_expansion:
        return None
    return profile


def _seeds(chunks: list[RetrievedChunk]) -> list[str]:
    seeds: list[str] = []
    for chunk in chunks:
        doc_id = str(chunk.document_id)
        if doc_id not in seeds:
            seeds.append(doc_id)
        if len(seeds) >= settings.graph_document_expansion_seed_documents:
            break
    return seeds


async def _allowed_documents(ctx: ChatContext) -> list[str] | None:
    """The run's scope cut to the readable documents (``None``: the whole organization)."""
    req = ctx.request
    scope = ctx.scope.document_ids
    limit = len(scope) if scope is not None else int(settings.graph_relation_readable_max_documents)
    async with ctx.sessions.short() as session:
        readable = await readable_document_ids(
            session,
            principal=req.principal,
            organization_id=req.organization_id,
            user_id=req.user_id,
            user_roles=list(req.user_roles),
            max_documents=limit,
            only_ids=scope,
            for_ai=True,
        )
    if readable is None:
        return None if scope is None else [str(doc_id) for doc_id in scope]
    return readable


def rag_profile_config(ctx: ChatContext) -> RagProfileConfig:
    """The run's RAG profile, or the defaults without one."""
    return _profile(ctx) or RagProfileConfig()


async def _relation_hits(ctx: ChatContext, seeds: list[str]) -> list[RelationHit]:
    reads = ctx.deps.document_relation_read_service
    allowed = await _allowed_documents(ctx)
    found = await asyncio.gather(
        *(
            reads.related_documents(
                organization_id=ctx.request.organization_id,
                document_id=seed,
                allowed_document_ids=allowed,
                limit=settings.graph_document_expansion_relations_per_seed,
            )
            for seed in seeds
        )
    )
    return [
        RelationHit(seed_document_id=seed, related=related)
        for seed, relations in zip(seeds, found, strict=True)
        for related in relations
    ]


async def keyword_candidates(
    ctx: ChatContext, session: AsyncSession, document_ids: list[UUID], per_document: int
) -> list[RetrievedChunk]:
    req = ctx.request
    deps = ctx.deps
    result = await deps.keyword_retrieval_service.search_chunks(
        session=session,
        query=ctx.question,
        organization_id=req.organization_id,
        document_ids=document_ids,
        top_k=len(document_ids) * per_document,
        index_versions=settings.active_index_versions,
        query_language=ctx.config.detected_language,
    )
    chunks = [
        RetrievedChunk(
            document_id=candidate.document_id,
            chunk_id=candidate.chunk_id,
            filename=candidate.filename,
            page_number=candidate.page_number,
            text=candidate.text,
            similarity_score=0.0,
            retrieval_source=RELATED_RETRIEVAL_SOURCE,
            keyword_score=candidate.keyword_score,
            chunk_level=candidate.chunk_level,
            parent_text=candidate.parent_text,
        )
        for candidate in result.candidates
    ]
    chunks = await deps.source_provenance_service.filter_active_chunks(
        session, organization_id=req.organization_id, chunks=chunks
    )
    return await filter_chunks_by_cite_access(
        session,
        principal=req.principal,
        organization_id=req.organization_id,
        user_id=req.user_id,
        user_roles=req.user_roles,
        chunks=chunks,
    )


async def profile_excluded_documents(
    ctx: ChatContext, session: AsyncSession, document_ids: list[UUID], profile: RagProfileConfig
) -> frozenset[str]:
    """Related documents the freshness rules exclude; their trust data joins the run's map."""
    ret = ctx.retrieval
    deps = ctx.deps
    trust_docs = await deps.document_repository_for_trust.get_documents_by_ids_for_trust(
        session, document_ids=document_ids, organization_id=ctx.request.organization_id
    )
    trust_map = deps.source_freshness_service.build_trust_map(trust_docs)  # type: ignore[arg-type]
    ret.freshness_trust_map = {**trust_map, **ret.freshness_trust_map}
    if not (profile.exclude_deprecated_docs or profile.exclude_expired_docs):
        return frozenset()
    result = deps.source_freshness_service.filter_excluded(
        chunk_document_ids=list(trust_map),
        trust_map=trust_map,
        exclude_deprecated=profile.exclude_deprecated_docs,
        exclude_expired=profile.exclude_expired_docs,
        org_stale_threshold_days=profile.stale_threshold_days,
    )
    return result.excluded_document_ids


async def _candidates(
    ctx: ChatContext, related_ids: list[str], profile: RagProfileConfig
) -> tuple[dict[str, list[RetrievedChunk]], int]:
    """Candidate chunks by related document, and how many the injection scan dropped."""
    ret = ctx.retrieval
    wanted = set(related_ids)
    selected_ids = {chunk.chunk_id for chunk in ret.selected_chunks}
    pool = [
        chunk
        for chunk in ret.retrieved_chunks
        if str(chunk.document_id) in wanted and chunk.chunk_id not in selected_ids
    ]
    found_docs = {str(chunk.document_id) for chunk in pool}
    per_document = settings.graph_document_expansion_chunks_per_document
    missing = [UUID(doc_id) for doc_id in related_ids if doc_id not in found_docs]
    async with ctx.sessions.short() as session:
        if missing:
            pool += await keyword_candidates(ctx, session, missing, per_document)
        excluded = await profile_excluded_documents(
            ctx, session, [UUID(doc_id) for doc_id in related_ids], profile
        )
    pool = [chunk for chunk in pool if str(chunk.document_id) not in excluded]
    scan = scan_retrieved_chunks(
        pool,
        action="drop",
        downrank_multiplier=settings.chat_context_injection_downrank_multiplier,
    )
    by_document: dict[str, list[RetrievedChunk]] = {}
    for chunk in scan.chunks:
        by_document.setdefault(str(chunk.document_id), []).append(chunk)
    return by_document, scan.flagged_count


async def _expand(ctx: ChatContext, profile: RagProfileConfig) -> tuple[ExpansionPlan, int]:
    ret = ctx.retrieval
    hits = await _relation_hits(ctx, _seeds(ret.selected_chunks))
    selected_docs = {str(chunk.document_id) for chunk in ret.selected_chunks}
    related_ids = related_document_order(hits, selected_docs)
    candidates, dropped = await _candidates(ctx, related_ids, profile) if related_ids else ({}, 0)
    plan = plan_expansion(
        selected=ret.selected_chunks,
        hits=hits,
        candidates=candidates,
        limits=ExpansionLimits(
            max_chunks=profile.graph_document_expansion_max_chunks,
            chunks_per_document=settings.graph_document_expansion_chunks_per_document,
            max_tokens=profile.graph_document_expansion_max_tokens,
        ),
    )
    return plan, dropped


def _record(plan: ExpansionPlan, dropped: int) -> RelatedSourcesRecord:
    return RelatedSourcesRecord(
        applied=bool(plan.sources or plan.superseded_document_ids),
        added_chunk_count=plan.added_chunk_count,
        superseded_document_ids=list(plan.superseded_document_ids),
        injection_dropped_count=dropped,
        sources=[
            RelatedSourceRecord(
                document_id=source.document_id,
                filename=source.filename,
                related_to_document_id=source.related_to_document_id,
                relation_type=source.relation_type,
                reason=source.reason,
                chunk_ids=list(source.chunk_ids),
                successor=source.successor,
            )
            for source in plan.sources
        ],
    )


async def apply_related_document_expansion(ctx: ChatContext) -> None:
    """Expand the reranked context with related documents' chunks (module docstring)."""
    profile = expansion_enabled(ctx)
    if profile is None:
        return
    ret = ctx.retrieval
    req = ctx.request
    if not ctx.deps.document_relation_read_service.is_available():
        ret.related_sources = RelatedSourcesRecord(unavailable=True)
        return
    started = perf_counter()
    try:
        outcome = await run_with_budget(ctx, STAGE, lambda: _expand(ctx, profile))
    except Exception as exc:
        record_stage_degradation(ctx, STAGE, "error")
        ret.related_sources = RelatedSourcesRecord(unavailable=True)
        log_query_event(
            event="query.related_expansion.failed",
            organization_id=req.principal.organization_id,
            user_id=req.principal.user_id,
            job_id=ctx.job_id,
            error=exc.__class__.__name__,
        )
        return
    ctx.latencies_ms[STAGE] = int((perf_counter() - started) * 1000)
    if not outcome.completed or outcome.value is None:
        ret.related_sources = RelatedSourcesRecord(unavailable=True)
        return
    plan, dropped = outcome.value
    ret.related_sources = _record(plan, dropped)
    if not ret.related_sources.applied:
        return
    ret.selected_chunks = plan.chunks
    log_query_event(
        event="query.related_expansion.applied",
        organization_id=req.principal.organization_id,
        user_id=req.principal.user_id,
        job_id=ctx.job_id,
        added_chunk_count=plan.added_chunk_count,
        related_document_count=len(plan.sources),
        superseded_count=len(plan.superseded_document_ids),
        injection_dropped_count=dropped,
        tokens_used=plan.tokens_used,
        latency_ms=ctx.latencies_ms[STAGE],
    )
