"""Backfill of document relations for documents indexed before 1.4.0 (R14-08).

``start_backfill`` writes the first outbox row; every batch queues a debounced relation sync
for the next ``GRAPH_BACKFILL_BATCH_SIZE`` indexed documents of the organization (keyset on
the document id, so the job is resumable from its cursor) and, when the batch was full,
chains the next batch after ``GRAPH_BACKFILL_DELAY_SECONDS`` through the outbox (the rate
limit). Idempotent: row dedupe keys name the job and the cursor, document syncs are
deduplicated per window and write only differences. The task carries ids only.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.application import outbox
from app.application.graph.relation_backfill_progress import (
    record_backfill_batch,
    record_backfill_started,
)
from app.application.graph.relation_events import request_relation_sync
from app.core.config import settings
from app.core.logging import get_logger
from app.core.settings.graph import document_relations_on
from app.models.document import Document
from app.models.enums import DocumentStatus

BACKFILL_TASK_NAME = "documents.graph_relations_backfill"
logger = get_logger("graph.relation_backfill")

SessionFactory = Callable[[], Any]


@dataclass(frozen=True)
class BackfillBatch:
    queued: int
    next_cursor: UUID | None
    documents: int = 0


def _kwargs(organization_id: UUID, job_id: UUID, after_id: UUID | None) -> dict[str, Any]:
    return {
        "organization_id": str(organization_id),
        "job_id": str(job_id),
        "after_id": str(after_id) if after_id else None,
    }


async def start_backfill(session: AsyncSession, organization_id: UUID) -> UUID:
    """Queue the first batch in the caller's transaction; returns the job id.

    Progress is written by ``announce_backfill`` once the caller has committed.
    """
    job_id = uuid4()
    await outbox.enqueue(
        session,
        organization_id=organization_id,
        task_name=BACKFILL_TASK_NAME,
        kwargs=_kwargs(organization_id, job_id, None),
        dedupe_key=f"graph_backfill:{job_id}:start",
    )
    return job_id


async def announce_backfill(session: AsyncSession, organization_id: UUID, job_id: UUID) -> None:
    """Record the started progress; call after the transaction of ``start_backfill`` committed."""
    total = await session.scalar(
        select(func.count())
        .select_from(Document)
        .where(
            Document.organization_id == organization_id,
            Document.status == DocumentStatus.indexed.value,
        )
    )
    await record_backfill_started(organization_id, job_id, documents_total=int(total or 0))


async def run_backfill_batch(
    session: AsyncSession,
    *,
    organization_id: UUID,
    job_id: UUID,
    after_id: UUID | None,
) -> BackfillBatch:
    """Queue syncs for one batch and chain the next one when this batch was full."""
    size = max(
        1,
        min(int(settings.graph_backfill_batch_size), settings.graph_relations_event_max_documents),
    )
    statement = select(Document.id).where(
        Document.organization_id == organization_id,
        Document.status == DocumentStatus.indexed.value,
    )
    if after_id is not None:
        statement = statement.where(Document.id > after_id)
    ids = list((await session.execute(statement.order_by(Document.id).limit(size))).scalars())
    queued = await request_relation_sync(session, ids, reason="backfill")
    next_cursor = ids[-1] if len(ids) == size else None
    if next_cursor is not None:
        await outbox.enqueue(
            session,
            organization_id=organization_id,
            task_name=BACKFILL_TASK_NAME,
            kwargs=_kwargs(organization_id, job_id, next_cursor),
            dedupe_key=f"graph_backfill:{job_id}:{next_cursor}",
            available_at=datetime.now(UTC)
            + timedelta(seconds=settings.graph_backfill_delay_seconds),
        )
    logger.info(
        "graph.relation_backfill.batch",
        organization_id=str(organization_id),
        job_id=str(job_id),
        documents=len(ids),
        queued=queued,
        finished=next_cursor is None,
    )
    return BackfillBatch(queued=queued, next_cursor=next_cursor, documents=len(ids))


async def run_backfill_task(
    session_factory: SessionFactory,
    *,
    organization_id: UUID,
    job_id: UUID,
    after_id: UUID | None,
) -> BackfillBatch:
    """One batch in its own transaction (no-op while relations are off)."""
    if not document_relations_on(settings):
        return BackfillBatch(queued=0, next_cursor=None)
    async with session_factory() as session:
        batch = await run_backfill_batch(
            session, organization_id=organization_id, job_id=job_id, after_id=after_id
        )
        await session.commit()
    # After the commit: a retried batch whose commit failed must not be counted twice.
    await record_backfill_batch(
        organization_id, job_id, documents=batch.documents, finished=batch.next_cursor is None
    )
    return batch
