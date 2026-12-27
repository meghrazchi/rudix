"""Relations between files in the chat context (on by default; no model call, no Neo4j).

Runs after rerank when the answer goes ahead and the older, profile-controlled expansion
(``_related_expansion``) is not in use. It reads the relations of the selected documents
from PostgreSQL, one query per version step, and lets ``plan_relation_context`` correct the
context: the current version instead of the old one, no repeated copies, and the amendment
or attachment an answer needs, within the tokens that retrieval already selected.

A related document is used only when it is indexed, inside the scope of the run, readable
for this person (the policy engine, which includes the permissions of a connector source)
and not kept from the assistant. The check comes before the plan, step by step: an
unreadable document is never walked through, and the answer never tells that one exists.
Candidate chunks then pass the same checks as the older expansion: active chunk, citation
access, freshness rules, and the scan for instructions inside documents.

A failure or an exhausted ``CHAT_STAGE_BUDGET_RELATED_EXPANSION_MS`` keeps the context as it
was. Logs carry counts and the error class only.
"""

from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass
from time import perf_counter
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.chat.permission_fingerprint import readable_document_ids
from app.application.chat.pipeline.context import ChatContext
from app.application.chat.pipeline.stages._related_expansion import (
    STAGE,
    apply_related_document_expansion,
    expansion_enabled,
    keyword_candidates,
    profile_excluded_documents,
    rag_profile_config,
)
from app.application.chat.pipeline.stages.policies import (
    record_stage_degradation,
    run_with_budget,
)
from app.core.config import settings
from app.core.logging import log_query_event
from app.domains.chat.schemas.related_sources import (
    OutdatedSourceRecord,
    RelatedSourceRecord,
    RelatedSourcesRecord,
)
from app.domains.chat.services.context_injection_scan import scan_retrieved_chunks
from app.domains.chat.services.relation_context import (
    MAX_VERSION_HOPS,
    RelationContext,
    is_newer,
    plan_relation_context,
    wanted_documents,
)
from app.domains.chat.services.retrieved_chunk import RetrievedChunk
from app.domains.documents.extraction.document_names import identifiers_in
from app.domains.documents.services.ai_restriction import drop_restricted_chunks, visible_to_ai
from app.domains.graph.schemas.document_relation_reads import RelatedDocument
from app.domains.graph.schemas.document_relations import DocumentRelationType
from app.domains.graph.services.relation_builders.references import identifier_patterns
from app.models.document import Document
from app.models.enums import DocumentStatus

MAX_SEEDS = 10
MAX_RELATED = 12
_CHUNKS_PER_DOCUMENT = 2
# A handbook that hundreds of files refer to: more relations would only cost access checks.
MAX_RELATIONS_PER_DOCUMENT = 30


@dataclass(frozen=True)
class _Outcome:
    context: RelationContext
    injection_dropped: int


def relation_context_enabled(ctx: ChatContext) -> bool:
    return (
        settings.document_relations_enabled
        and settings.chat_relation_context_enabled
        and not ctx.generation.not_found
        and bool(ctx.retrieval.selected_chunks)
    )


async def _usable(
    ctx: ChatContext, session: AsyncSession, document_ids: Collection[str]
) -> dict[str, str]:
    """``id -> file name`` of the documents the person and the assistant may use."""
    scope = ctx.scope.document_ids
    ids = {UUID(doc_id) for doc_id in document_ids}
    if scope is not None:
        ids &= set(scope)
    if not ids:
        return {}
    req = ctx.request
    rows = await session.execute(
        select(Document.id, Document.filename).where(
            Document.organization_id == req.organization_id,
            Document.id.in_(ids),
            Document.status == DocumentStatus.indexed.value,
            visible_to_ai(),
        )
    )
    names = {str(doc_id): name for doc_id, name in rows.all()}
    readable = await readable_document_ids(
        session,
        principal=req.principal,
        organization_id=req.organization_id,
        user_id=req.user_id,
        user_roles=list(req.user_roles),
        max_documents=len(ids),
        only_ids=sorted(ids),
        for_ai=True,
    )
    if readable is None:
        return names
    return {doc_id: names[doc_id] for doc_id in readable if doc_id in names}


def _strongest(rows: list[RelatedDocument]) -> list[RelatedDocument]:
    """The relations worth a look: references last, they are the ones a file can have many of."""
    ranked = sorted(rows, key=lambda r: r.relation_type is DocumentRelationType.REFERENCES)
    return ranked[:MAX_RELATIONS_PER_DOCUMENT]


async def _relations(
    ctx: ChatContext, session: AsyncSession, documents: list[str]
) -> tuple[dict[str, list[RelatedDocument]], dict[str, str]]:
    """Usable relations of the documents, following newer versions, and the file names."""
    names = {str(c.document_id): c.filename for c in ctx.retrieval.selected_chunks}
    relations: dict[str, list[RelatedDocument]] = {}
    frontier = documents
    for _hop in range(MAX_VERSION_HOPS + 1):
        read = await ctx.deps.document_relation_read_service.related_to_many(
            organization_id=ctx.request.organization_id, document_ids=frontier, session=session
        )
        found = {document: _strongest(rows) for document, rows in read.items()}
        others = {r.document_id for rows in found.values() for r in rows} - names.keys()
        names |= await _usable(ctx, session, others)
        follow: list[str] = []
        for document, rows in found.items():
            relations[document] = [r for r in rows if r.document_id in names]
            follow += [
                r.document_id
                for r in relations[document]
                if is_newer(r) or r.relation_type is DocumentRelationType.DUPLICATE_OF
            ]
        frontier = [d for d in dict.fromkeys(follow) if d not in relations][:MAX_RELATED]
        if not frontier:
            break
    return relations, names


async def _candidates(
    ctx: ChatContext, session: AsyncSession, wanted: list[str]
) -> tuple[dict[str, list[RetrievedChunk]], int]:
    """Chunks of the wanted documents, and how many the scan for instructions dropped."""
    ret = ctx.retrieval
    selected = {chunk.chunk_id for chunk in ret.selected_chunks}
    documents = [UUID(doc_id) for doc_id in wanted]
    pool = [chunk for chunk in ret.retrieved_chunks if str(chunk.document_id) in set(wanted)]
    pool += await keyword_candidates(ctx, session, documents, _CHUNKS_PER_DOCUMENT)
    pool = await drop_restricted_chunks(
        session, organization_id=ctx.request.organization_id, chunks=pool
    )
    excluded = await profile_excluded_documents(ctx, session, documents, rag_profile_config(ctx))
    by_id = {
        chunk.chunk_id: chunk
        for chunk in reversed(pool)
        if chunk.chunk_id not in selected and str(chunk.document_id) not in excluded
    }
    scan = scan_retrieved_chunks(
        list(reversed(by_id.values())),
        action="drop",
        downrank_multiplier=settings.chat_context_injection_downrank_multiplier,
    )
    found: dict[str, list[RetrievedChunk]] = {}
    for chunk in scan.chunks:
        found.setdefault(str(chunk.document_id), []).append(chunk)
    return found, scan.flagged_count


async def _plan(ctx: ChatContext) -> _Outcome:
    ret = ctx.retrieval
    documents = list(dict.fromkeys(str(c.document_id) for c in ret.selected_chunks))[:MAX_SEEDS]
    async with ctx.sessions.short() as session:
        relations, names = await _relations(ctx, session, documents)
        if not any(relations.values()):
            return _Outcome(RelationContext(chunks=ret.selected_chunks), 0)
        wanted = wanted_documents(documents, relations, MAX_RELATED)
        candidates, dropped = await _candidates(ctx, session, wanted) if wanted else ({}, 0)
    context = plan_relation_context(
        ctx.question,
        selected=ret.selected_chunks,
        retrieved=ret.retrieved_chunks,
        relations=relations,
        candidates=candidates,
        names=names,
        numbers=identifiers_in(ctx.question, identifier_patterns()),
    )
    return _Outcome(context, dropped)


def _record(outcome: _Outcome) -> RelatedSourcesRecord:
    context = outcome.context
    return RelatedSourcesRecord(
        applied=context.changed,
        added_chunk_count=sum(len(source.chunk_ids) for source in context.sources),
        superseded_document_ids=[source.document_id for source in context.outdated],
        injection_dropped_count=outcome.injection_dropped,
        copies_removed_count=context.copies_removed,
        outdated=[
            OutdatedSourceRecord(
                document_id=source.document_id,
                filename=source.filename,
                current_document_id=source.current_document_id,
                current_filename=source.current_filename,
                removed=source.removed,
            )
            for source in context.outdated
        ],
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
            for source in context.sources
        ],
    )


async def apply_file_relations(ctx: ChatContext) -> None:
    """Correct the selected context with the relations of its documents."""
    if expansion_enabled(ctx) is not None:
        await apply_related_document_expansion(ctx)
        return
    if not relation_context_enabled(ctx):
        return
    req = ctx.request
    started = perf_counter()
    try:
        result = await run_with_budget(ctx, STAGE, lambda: _plan(ctx))
    except Exception as exc:
        record_stage_degradation(ctx, STAGE, "error")
        log_query_event(
            event="query.relation_context.failed",
            organization_id=req.principal.organization_id,
            user_id=req.principal.user_id,
            job_id=ctx.job_id,
            error=exc.__class__.__name__,
        )
        return
    ctx.latencies_ms[STAGE] = int((perf_counter() - started) * 1000)
    if not result.completed or result.value is None or not result.value.context.changed:
        return
    context = result.value.context
    ctx.retrieval.selected_chunks = context.chunks
    ctx.retrieval.related_sources = _record(result.value)
    log_query_event(
        event="query.relation_context.applied",
        organization_id=req.principal.organization_id,
        user_id=req.principal.user_id,
        job_id=ctx.job_id,
        related_document_count=len(context.sources),
        outdated_count=len(context.outdated),
        copies_removed=context.copies_removed,
        injection_dropped_count=result.value.injection_dropped,
        latency_ms=ctx.latencies_ms[STAGE],
    )
