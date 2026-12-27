"""The graph part of a document deletion (R14-04).

``remove_stored_relations`` deletes the document's relations and link keys in PostgreSQL.
``remove_document_graph`` calls it, and clears the document's entity facts and removes its ``Document``
node, chunks, extraction runs and every document relation (``GraphService``). It never
blocks the deletion: the graph is derived data, a failure is logged as the ``delete_graph``
stage with the exception class only, and the R14-01 consistency check reports what is left.

``resync_related_documents`` queues a debounced relation sync (``documents.graph_relations
_sync``, through the outbox) for the documents the deleted one was linked to. It commits
right after the graph step, before the metadata transaction: a retry after a failed metadata
commit finds no edges, so the ids would otherwise be lost. The document is ``deleting`` by
then and the syncs are debounced, so their builders skip it and, for example, a
``VERSION_OF`` chain closes over the gap. Best effort as well: the next event, ingestion, or the backfill
catches up when queuing fails.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from app.application.graph.relation_events import request_relation_sync
from app.core.logging import get_logger
from app.domains.graph.repositories.document_graph_versions import (
    bump_document_graph_versions,
)
from app.domains.graph.repositories.document_vector_repository import DocumentVectorRepository
from app.domains.graph.repositories.stored_relation_repository import (
    related_document_ids,
    remove_document_relations,
)

logger = get_logger("worker.ingestion")

DELETE_GRAPH_STAGE = "delete_graph"


async def remove_document_vector(document: Any) -> None:
    """Delete the document's similarity vector (R14-06); never raises."""
    # Not gated on the flags: a point written before a flag went off must still go.
    try:
        await DocumentVectorRepository().delete(
            organization_id=document.organization_id, document_id=document.id
        )
    except Exception as exc:
        logger.warning(
            "graph.document_vector.delete_failed",
            organization_id=str(document.organization_id),
            document_id=str(document.id),
            error_type=type(exc).__name__,
        )


async def remove_stored_relations(deps: Any, document: Any) -> list[UUID]:
    """Delete the document's relations in PostgreSQL; returns the related documents."""
    try:
        async with deps.SessionLocal() as session:
            related = await related_document_ids(session, document)
            await remove_document_relations(session, document)
            await session.commit()
    except Exception as exc:
        logger.warning(
            "graph.stored_relations.delete_failed",
            organization_id=str(document.organization_id),
            document_id=str(document.id),
            error_type=type(exc).__name__,
        )
        return []
    return related


async def remove_document_graph(
    deps: Any,
    document: Any,
    *,
    request_id: str | None,
    organization_id: str,
    user_id: str,
) -> list[UUID]:
    """Remove the document from the graph; returns the related document ids to re-sync."""

    def failed(error_type: str) -> list[UUID]:
        deps.log_document_event(
            event="document.pipeline.stage",
            document_id=str(document.id),
            request_id=request_id,
            organization_id=organization_id,
            user_id=user_id,
            stage=DELETE_GRAPH_STAGE,
            stage_status="failed",
            error_type=error_type,
        )
        return related

    related = await remove_stored_relations(deps, document)
    await remove_document_vector(document)
    try:
        result = await deps.graph_service.clear_document_graph_facts(
            organization_id=document.organization_id,
            document_id=document.id,
            delete_document_node=True,
        )
    except Exception as exc:
        return failed(type(exc).__name__)
    outcome: dict[str, Any] = result if isinstance(result, dict) else {}
    if outcome.get("document_graph_delete_failed"):
        return failed("GraphDeleteFailed")
    for value in outcome.get("related_document_ids") or []:
        try:
            found = UUID(str(value))
        except ValueError:
            continue
        if found not in related:
            related.append(found)
    # R14-07: orphan cached relation reads of the document and of its former neighbours.
    await bump_document_graph_versions(document.organization_id, [document.id, *related])
    return related


async def resync_related_documents(
    deps: Any, document_ids: list[UUID], *, organization_id: str
) -> int:
    """Queue a relation sync for each related document; returns the rows queued."""
    if not document_ids:
        return 0
    try:
        async with deps.SessionLocal() as session:
            queued = await request_relation_sync(session, document_ids, reason="document_deleted")
            await session.commit()
    except Exception as exc:
        logger.warning(
            "graph.relation_events.delete_resync_failed",
            organization_id=organization_id,
            documents=len(document_ids),
            error_type=type(exc).__name__,
        )
        return 0
    return queued
