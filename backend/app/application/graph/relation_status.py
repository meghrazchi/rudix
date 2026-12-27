"""Status of the document relation graph for one organization (R14-08).

Counts per relation type and the last change come from the stored relations (from Neo4j while
``DOCUMENT_RELATIONS_ENABLED`` is off); the sync outcomes come
from Postgres (``documents.graph_relations_status`` of indexed documents). A graph that
cannot be read reports ``unavailable`` with empty counts instead of failing the page.
"""

from __future__ import annotations

from typing import Literal
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.graph.relation_backfill_progress import read_backfill_progress
from app.core.config import settings
from app.domains.graph.repositories.document_relation_queries import (
    DocumentRelationQueries,
    GraphReadFailed,
)
from app.domains.graph.repositories.document_relation_stats import RelationCounts, relation_counts
from app.domains.graph.repositories.stored_relation_repository import stored_relation_counts
from app.domains.graph.schemas.relation_admin import RelationStatusResponse, RelationSyncCounts
from app.models.document import Document
from app.models.enums import DocumentStatus, GraphRelationsStatus


async def _sync_counts(session: AsyncSession, organization_id: UUID) -> RelationSyncCounts:
    rows = await session.execute(
        select(Document.graph_relations_status, func.count())
        .where(
            Document.organization_id == organization_id,
            Document.status == DocumentStatus.indexed.value,
        )
        .group_by(Document.graph_relations_status)
    )
    by_status = {status: int(count) for status, count in rows.all()}
    known = {s.value for s in GraphRelationsStatus}
    return RelationSyncCounts(
        completed=by_status.get(GraphRelationsStatus.completed.value, 0),
        partial=by_status.get(GraphRelationsStatus.partial.value, 0),
        failed=by_status.get(GraphRelationsStatus.failed.value, 0),
        skipped=by_status.get(GraphRelationsStatus.skipped.value, 0),
        not_synced=sum(c for s, c in by_status.items() if s not in known),
    )


async def relation_status(session: AsyncSession, organization_id: UUID) -> RelationStatusResponse:
    documents = await _sync_counts(session, organization_id)
    try:
        if settings.document_relations_enabled:
            counts = RelationCounts(*await stored_relation_counts(session, organization_id))
        elif not DocumentRelationQueries().is_available():
            raise GraphReadFailed("graph_unavailable")
        else:
            counts = await relation_counts(organization_id)
        graph_status: Literal["ok", "unavailable"] = "ok"
    except GraphReadFailed:
        counts = RelationCounts(by_type={}, last_changed_at=None)
        graph_status = "unavailable"
    return RelationStatusResponse(
        graph_status=graph_status,
        relations_by_type=counts.by_type,
        relations_total=sum(counts.by_type.values()),
        last_relation_change_at=counts.last_changed_at,
        documents=documents,
        failures=documents.failed + documents.partial,
        backfill=await read_backfill_progress(organization_id),
    )
