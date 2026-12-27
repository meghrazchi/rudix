"""Document relation sync task: ``documents.graph_relations_sync`` (1.4.0, R14-03).

Published by the ``outbox.relay`` beat task for the rows ``request_relation_sync`` queued
(one per document per debounce window). ``RudixTask`` binds it to its ``organization_id``
kwarg, so every session runs under that tenant, and the sync filters by organization again.
Idempotent: it writes only the difference between Postgres and the graph. A failed sync is
recorded as ``graph_relations_status=failed`` and never raised, so the broker does not
redeliver it; the next change or the backfill repairs it. Arguments are ids only.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from sqlalchemy import select

from app.application.graph.relation_backfill import BACKFILL_TASK_NAME, run_backfill_task
from app.application.graph.relation_events import request_relation_sync
from app.application.graph.relation_sync import run_relation_sync
from app.core.config import settings
from app.core.settings.graph import document_relations_on
from app.db.session import SessionLocal, maintenance_session
from app.domains.graph.repositories.stored_relation_repository import without_link_keys
from app.models.document import Document
from app.models.enums import DocumentStatus, GraphRelationsStatus
from app.workers.async_runtime import run_async
from app.workers.base_task import RudixTask
from app.workers.celery_app import celery_app

SYNC_TASK_NAME = "documents.graph_relations_sync"


@celery_app.task(name=SYNC_TASK_NAME, bind=True, base=RudixTask, ignore_result=True)
def sync_document_relations_task(
    self: RudixTask,
    *,
    organization_id: str,
    document_id: str,
    job_id: str | None = None,
    request_id: str | None = None,
    user_id: str | None = None,
) -> dict[str, str]:
    """Sync the relations of one document.

    ``job_id`` is sent by the failed-job dashboard retry; ``request_id`` and ``user_id`` are
    accepted for signature parity with ``documents.graph_reindex`` and ignored.
    """
    outcome = run_async(
        run_relation_sync(
            SessionLocal,
            organization_id=UUID(organization_id),
            document_id=UUID(document_id),
        )
    )
    return {"status": outcome.status.value}


REPAIR_TASK_NAME = "documents.graph_relations_repair"


async def _queue_syncs(condition: Any, order: Any, limit: int, reason: str) -> int:
    # Cross-tenant beat task: maintenance session; each sync is bound to its own organization.
    async with maintenance_session() as session, session.begin():
        rows = await session.execute(
            select(Document.id)
            .where(condition, Document.status == DocumentStatus.indexed.value)
            .order_by(order, Document.id)
            .limit(limit)
        )
        ids = list(rows.scalars())
        size = int(settings.graph_relations_event_max_documents)
        return sum(
            [
                await request_relation_sync(session, ids[start : start + size], reason=reason)
                for start in range(0, len(ids), size)
            ]
        )


async def _queue_failed_syncs() -> int:
    """Queue debounced syncs: failed and partial ones, and documents never looked at.

    The second group fills in the documents indexed before relations existed, the newest
    first, so an upgraded installation needs no manual backfill.
    """
    if not document_relations_on(settings):
        return 0
    failed = (GraphRelationsStatus.failed.value, GraphRelationsStatus.partial.value)
    queued = await _queue_syncs(
        Document.graph_relations_status.in_(failed),
        Document.updated_at,
        int(settings.graph_similarity_repair_batch_size),
        "repair",
    )
    if settings.document_relations_enabled and settings.graph_references_enabled:
        queued += await _queue_syncs(
            without_link_keys(),
            Document.created_at.desc(),
            int(settings.graph_relations_catch_up_batch_size),
            "catch_up",
        )
    return queued


@celery_app.task(name=REPAIR_TASK_NAME, bind=True, base=RudixTask, ignore_result=True)
def repair_document_relations_task(self: RudixTask) -> dict[str, int]:
    """Beat task: re-queue failed relation syncs, and queue documents that never had one."""
    return {"queued": run_async(_queue_failed_syncs())}


@celery_app.task(name=BACKFILL_TASK_NAME, bind=True, base=RudixTask, ignore_result=True)
def backfill_document_relations_task(
    self: RudixTask,
    *,
    organization_id: str,
    job_id: str,
    after_id: str | None = None,
) -> dict[str, int | bool]:
    """Queue relation syncs for one batch of an organization's documents (see docs/21)."""
    batch = run_async(
        run_backfill_task(
            SessionLocal,
            organization_id=UUID(organization_id),
            job_id=UUID(job_id),
            after_id=UUID(after_id) if after_id else None,
        )
    )
    return {"queued": batch.queued, "finished": batch.next_cursor is None}
