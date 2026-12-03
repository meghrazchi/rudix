"""Document relation sync task: ``documents.graph_relations_sync`` (1.4.0, R14-03).

Published by the ``outbox.relay`` beat task for the rows ``request_relation_sync`` queued
(one per document per debounce window). ``RudixTask`` binds it to its ``organization_id``
kwarg, so every session runs under that tenant, and the sync filters by organization again.
Idempotent: it writes only the difference between Postgres and the graph. A failed sync is
recorded as ``graph_relations_status=failed`` and never raised, so the broker does not
redeliver it; the next change or the backfill repairs it. Arguments are ids only.
"""

from __future__ import annotations

from uuid import UUID

from app.application.graph.relation_sync import run_relation_sync
from app.db.session import SessionLocal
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
