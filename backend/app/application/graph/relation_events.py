"""Ask for a document relation sync after a change outside ingestion (R14-03).

Collection membership, taxonomy values, version promotion, trust status, connector moves
and renames, and new citations change what the metadata builders return. The caller writes
a ``documents.graph_relations_sync`` outbox row in its own transaction, so the request is
queued exactly when the change commits and a rolled-back change queues nothing.

Debounce: the row is delayed to the end of the current ``GRAPH_RELATIONS_DEBOUNCE_SECONDS``
window and its dedupe key names the document and the window, so any number of changes to a
document inside a window collapse into one sync that runs after the window closes (and so
sees all of them). The ``outbox.relay`` beat task publishes the row. The sync is idempotent
and writes only the difference, so a duplicate or retried row is harmless.

Organization ids are read from the documents themselves, never taken from the caller, so a
document id that belongs to another organization can only queue a sync for its own one. The
helper does nothing while relations are off (``document_relations_on``; no query, no row).
Memberships, tags, common citations, similarity and version records only feed relations that live in Neo4j, so
without it a cited answer or a collection change queues nothing.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.application import outbox
from app.core.config import settings
from app.core.logging import get_logger
from app.core.settings.graph import document_relations_on
from app.models.document import Document

SYNC_TASK_NAME = "documents.graph_relations_sync"

# Changes that only the builders of the Neo4j copy read. A new version is one of them: the
# ingestion of its content ends with a relation sync of its own.
NEO4J_REASONS = frozenset(
    {"citations", "collection", "dynamic_collection", "similarity_changed", "taxonomy", "version"}
)

logger = get_logger("graph.relation_events")


def window_end(now: datetime, interval_seconds: int) -> tuple[int, datetime]:
    """``(window number, end of that window)`` for a debounce interval."""
    window = int(now.timestamp() // interval_seconds)
    return window, datetime.fromtimestamp((window + 1) * interval_seconds, UTC)


async def request_relation_sync(
    session: AsyncSession,
    document_ids: Iterable[UUID],
    *,
    reason: str,
    now: datetime | None = None,
) -> int:
    """Queue a debounced relation sync per document; returns how many rows were added."""
    if not document_relations_on(settings):
        return 0
    if reason in NEO4J_REASONS and not settings.enterprise_graph_enabled:
        return 0
    ids = list(dict.fromkeys(document_ids))
    limit = int(settings.graph_relations_event_max_documents)
    if len(ids) > limit:
        logger.warning(
            "graph.relation_events.truncated", reason=reason, requested=len(ids), limit=limit
        )
        ids = ids[:limit]
    if not ids:
        return 0
    rows = (
        await session.execute(
            select(Document.id, Document.organization_id).where(Document.id.in_(ids))
        )
    ).all()
    window, available_at = window_end(
        now or datetime.now(UTC), int(settings.graph_relations_debounce_seconds)
    )
    queued = 0
    for document_id, organization_id in rows:
        added = await outbox.enqueue(
            session,
            organization_id=organization_id,
            task_name=SYNC_TASK_NAME,
            kwargs={"organization_id": str(organization_id), "document_id": str(document_id)},
            dedupe_key=f"graph_relations:{document_id}:{window}",
            available_at=available_at,
        )
        queued += 1 if added is not None else 0
    logger.info("graph.relation_events.queued", reason=reason, queued=queued, requested=len(ids))
    return queued


async def request_relation_sync_for_external_item(
    session: AsyncSession, external_item_id: UUID, *, reason: str
) -> int:
    """Sync the document ingested from a connector item (a move or rename of the item)."""
    if not document_relations_on(settings):
        return 0
    found = await session.execute(
        select(Document.id).where(Document.connector_external_item_id == external_item_id)
    )
    return await request_relation_sync(session, found.scalars().all(), reason=reason)
