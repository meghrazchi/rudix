"""Organization archive beat tasks (1.7.0, R17-03).

``portability.archives.purge_expired`` runs every ``PORTABILITY_RETENTION_INTERVAL_SECONDS``
on the default queue. Export and import job tasks (later packages) run on the
``portability`` queue (``settings.celery_queue_portability``), consumed by the ingest pool.
"""

from __future__ import annotations

from typing import Any

from app.clients.minio_client import get_minio_client
from app.core.logging import get_logger
from app.db.session import maintenance_session
from app.domains.portability.services.retention import purge_expired
from app.workers.async_runtime import run_async
from app.workers.base_task import RudixTask
from app.workers.celery_app import celery_app

_logger = get_logger("events.portability")


async def _purge_async() -> dict[str, Any]:
    client = get_minio_client()
    if client is None:
        _logger.warning("portability.retention.storage_unavailable")
        return {"expired": 0, "objects_deleted": 0, "failed": 0, "skipped": 1}
    async with maintenance_session() as session:
        result: dict[str, Any] = dict(await purge_expired(session, client))
        await session.commit()
    return result


@celery_app.task(
    name="portability.archives.purge_expired", bind=True, base=RudixTask, ignore_result=True
)
def purge_expired_archives(self: RudixTask) -> dict[str, Any]:
    """Delete expired archives and uploaded import files."""
    return run_async(_purge_async())
