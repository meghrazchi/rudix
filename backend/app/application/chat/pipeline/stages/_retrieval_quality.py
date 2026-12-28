"""Retrieval quality defaults of the retrieve stage (1.2.0, R12-10).

- ``hybrid_weights``: the RAG profile's hybrid weights replace the deployment defaults.
- ``narrow_by_query_filters``: deterministic file-type and year filters from the question
  narrow the authorised document ids before the vector and keyword searches. The narrowed set
  is always a subset of ``ctx.scope.document_ids`` and of the organisation's documents; a
  filter that matches no document is not applied (no false "not found").
- ``collapse_duplicate_chunks``: chunks with an equal ``chunk_hash`` are collapsed before
  rerank and packing.
- ``not_found_threshold``: the profile's calibrated threshold over the deployment default.

Logs carry counts and filter kinds only, never the question or document text.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from uuid import UUID

from sqlalchemy import ColumnElement, and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.chat.pipeline.context import ChatContext
from app.core.config import settings
from app.core.logging import log_query_event
from app.core.metrics import record_chat_retrieval_quality
from app.core.token_profile import token_flag
from app.domains.chat.services.near_duplicates import collapse_near_duplicates
from app.domains.chat.services.query_filters import QueryFilters, extract_query_filters
from app.domains.chat.services.retrieved_chunk import RetrievedChunk
from app.domains.rag_profiles.schemas.rag_profiles import RagProfileConfig
from app.models.document import Document, DocumentChunk

# A whole-organisation scope (no document ids) is narrowed only when the match stays small.
MAX_NARROWED_DOCUMENTS = 5_000


def _profile_config(ctx: ChatContext) -> RagProfileConfig | None:
    profile = ctx.config.rag_profile
    if profile is None:
        return None
    return RagProfileConfig.model_validate(dict(profile.config))


def hybrid_weights(ctx: ChatContext) -> tuple[float, float]:
    """(vector weight, exact-match boost): the RAG profile's, else the deployment's."""
    cfg = _profile_config(ctx)
    vector = settings.hybrid_retrieval_vector_weight
    boost = settings.hybrid_retrieval_exact_match_boost
    if cfg is None:
        return vector, boost
    # The API stores a full model_dump, so "explicitly set" cannot be detected. A profile value
    # equal to the schema default means "not tuned" and keeps the deployment setting.
    fields = RagProfileConfig.model_fields
    if cfg.hybrid_vector_weight != fields["hybrid_vector_weight"].default:
        vector = cfg.hybrid_vector_weight
    if cfg.hybrid_exact_match_boost != fields["hybrid_exact_match_boost"].default:
        boost = cfg.hybrid_exact_match_boost
    return vector, boost


def not_found_threshold(ctx: ChatContext) -> float:
    """The profile's calibrated not-found threshold, else CONFIDENCE_NOT_FOUND_THRESHOLD."""
    cfg = _profile_config(ctx)
    if cfg is not None and cfg.not_found_threshold is not None:
        return cfg.not_found_threshold
    return settings.confidence_not_found_threshold


def _year_bounds(filters: QueryFilters) -> tuple[date | None, date | None]:
    start = date(filters.year_from, 1, 1) if filters.year_from is not None else None
    end = date(filters.year_to, 12, 31) if filters.year_to is not None else None
    return start, end


def _date_condition(filters: QueryFilters) -> ColumnElement[bool] | None:
    start, end = _year_bounds(filters)
    if start is None and end is None:
        return None
    effective: list[ColumnElement[bool]] = []
    created: list[ColumnElement[bool]] = []
    if start is not None:
        effective.append(Document.effective_date >= start)
        created.append(Document.created_at >= datetime(start.year, 1, 1, tzinfo=UTC))
    if end is not None:
        effective.append(Document.effective_date <= end)
        created.append(Document.created_at < datetime(end.year + 1, 1, 1, tzinfo=UTC))
    return or_(
        and_(Document.effective_date.is_not(None), *effective),
        and_(Document.effective_date.is_(None), *created),
    )


async def narrow_by_query_filters(ctx: ChatContext, db_session: AsyncSession) -> list[UUID] | None:
    """The document ids the filters keep, or ``None`` when no filter applies.

    ``None`` means "search the unchanged scope". Filters from the question that match no
    document of the scope are skipped.
    """
    if not settings.chat_query_filters_enabled:
        return None
    filters = extract_query_filters(ctx.question)
    if filters.empty:
        return None
    organization_id = ctx.request.organization_id
    scope_ids = ctx.scope.document_ids
    stmt = select(Document.id).where(Document.organization_id == organization_id)
    if scope_ids is not None:
        stmt = stmt.where(Document.id.in_(scope_ids))
    else:
        stmt = stmt.where(Document.status == "indexed")
    if filters.file_types:
        stmt = stmt.where(Document.file_type.in_(filters.file_types))
    condition = _date_condition(filters)
    if condition is not None:
        stmt = stmt.where(condition)
    rows = (await db_session.execute(stmt.limit(MAX_NARROWED_DOCUMENTS + 1))).scalars().all()
    narrowed = list(rows)
    too_wide = scope_ids is None and len(narrowed) > MAX_NARROWED_DOCUMENTS
    every = False
    if narrowed and not too_wide:
        if scope_ids is not None:
            every = len(narrowed) == len(scope_ids)
        else:
            total = await db_session.scalar(
                select(func.count())
                .select_from(Document)
                .where(Document.organization_id == organization_id, Document.status == "indexed")
            )
            every = len(narrowed) == total
    if not narrowed or too_wide or every:
        record_chat_retrieval_quality("query_filters", "skipped")
        return None
    record_chat_retrieval_quality("query_filters", "applied")
    log_query_event(
        event="query.retrieval.filters_applied",
        organization_id=str(organization_id),
        user_id=str(ctx.request.user_id),
        job_id=ctx.job_id,
        filter_kinds=filters.kinds(),
        document_count=len(narrowed),
    )
    return narrowed


async def collapse_duplicate_chunks(
    ctx: ChatContext, db_session: AsyncSession, chunks: list[RetrievedChunk]
) -> list[RetrievedChunk]:
    """Collapse chunks sharing a ``chunk_hash``; the best-scored of each group survives."""
    if not token_flag("chat_near_duplicate_collapse_enabled") or len(chunks) < 2:
        return chunks
    rows = await db_session.execute(
        select(DocumentChunk.id, DocumentChunk.chunk_hash)
        .join(Document, Document.id == DocumentChunk.document_id)
        .where(
            Document.organization_id == ctx.request.organization_id,
            DocumentChunk.id.in_([chunk.chunk_id for chunk in chunks]),
            DocumentChunk.chunk_hash.is_not(None),
        )
    )
    hashes: dict[UUID, str | None] = {row[0]: row[1] for row in rows.all()}
    result = collapse_near_duplicates(chunks, hashes)
    if result.collapsed_count:
        record_chat_retrieval_quality("near_duplicates", "collapsed", result.collapsed_count)
        log_query_event(
            event="query.retrieval.duplicates_collapsed",
            organization_id=str(ctx.request.organization_id),
            user_id=str(ctx.request.user_id),
            job_id=ctx.job_id,
            collapsed_count=result.collapsed_count,
            kept_count=len(result.chunks),
        )
    return result.chunks
