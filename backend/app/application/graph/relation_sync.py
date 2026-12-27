"""Run one document relation sync and record its outcome (R14-03).

Shared by the ``graph_relations`` ingestion stage and the ``documents.graph_relations_sync``
task, so both behave the same: the metadata builders compute the relations, the relation
service writes the delta, and ``documents.graph_relations_status`` records the outcome. A
failure never raises: the graph is derived data, and a failed sync is retried by the next
event, the next ingestion, or the backfill (R14-10). Outcomes carry counts and a status,
never document text, and logs carry the exception class only.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.logging import get_logger
from app.core.metrics_workers import record_graph_relation_sync
from app.core.settings.graph import document_relations_on
from app.domains.graph.schemas.document_relations import RelationSyncStatus
from app.domains.graph.services.graph_relation_service import GraphRelationService
from app.domains.graph.services.relation_builders import metadata_relation_service
from app.models.document import Document
from app.models.enums import GraphRelationsStatus

logger = get_logger("graph.relation_sync")

SessionFactory = Callable[[], Any]

_STATUS_BY_SYNC = {
    RelationSyncStatus.SYNCED: GraphRelationsStatus.completed,
    RelationSyncStatus.PARTIAL: GraphRelationsStatus.partial,
    RelationSyncStatus.FAILED: GraphRelationsStatus.failed,
    RelationSyncStatus.GRAPH_UNAVAILABLE: GraphRelationsStatus.failed,
}


@dataclass(frozen=True)
class RelationSyncOutcome:
    status: GraphRelationsStatus
    counts: dict[str, int] = field(default_factory=dict)
    error_type: str | None = None

    def as_metrics(self) -> dict[str, Any]:
        metrics: dict[str, Any] = {"graph_relations_status": self.status.value, **self.counts}
        if self.error_type:
            metrics["error_type"] = self.error_type
        return metrics


async def record_relations_status(
    session_factory: SessionFactory,
    *,
    organization_id: UUID,
    document_id: UUID,
    status: GraphRelationsStatus,
) -> None:
    """Write the status on the document (scoped to its organization); never raises."""
    try:
        async with session_factory() as session:
            await session.execute(
                update(Document)
                .where(Document.id == document_id, Document.organization_id == organization_id)
                .values(graph_relations_status=status.value)
                .execution_options(synchronize_session=False)
            )
            await session.commit()
    except Exception as exc:
        logger.warning(
            "graph.relation_sync.status_write_failed",
            organization_id=str(organization_id),
            document_id=str(document_id),
            error_type=type(exc).__name__,
        )


async def _sync(
    session_factory: SessionFactory,
    service: GraphRelationService,
    organization_id: UUID,
    document_id: UUID,
) -> RelationSyncOutcome:
    async with session_factory() as session:
        session_: AsyncSession = session
        result = await service.sync_document(session_, organization_id, document_id)
        # Builders may store what they found (R14-05 references); the graph write is done.
        await session_.commit()
    counts = {
        "created": result.created,
        "updated": result.updated,
        "deleted": result.deleted,
        "unchanged": result.unchanged,
        "failed_batches": result.failed_batches,
    }
    return RelationSyncOutcome(_STATUS_BY_SYNC[result.status], counts)


async def run_relation_sync(
    session_factory: SessionFactory,
    *,
    organization_id: UUID,
    document_id: UUID,
    service: GraphRelationService | None = None,
) -> RelationSyncOutcome:
    """Sync the relations of one document and record the outcome on the document."""
    if not document_relations_on(settings):
        outcome = RelationSyncOutcome(GraphRelationsStatus.skipped)
    else:
        started = time.monotonic()
        try:
            outcome = await _sync(
                session_factory,
                service or metadata_relation_service(),
                organization_id,
                document_id,
            )
        except Exception as exc:
            logger.warning(
                "graph.relation_sync.failed",
                organization_id=str(organization_id),
                document_id=str(document_id),
                error_type=type(exc).__name__,
            )
            outcome = RelationSyncOutcome(
                GraphRelationsStatus.failed, error_type=type(exc).__name__
            )
        record_graph_relation_sync(outcome.status.value, time.monotonic() - started)
    await record_relations_status(
        session_factory,
        organization_id=organization_id,
        document_id=document_id,
        status=outcome.status,
    )
    return outcome
