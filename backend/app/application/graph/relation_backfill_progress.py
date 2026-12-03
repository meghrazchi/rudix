"""Progress of the latest relation backfill job of an organization (R14-10).

One small JSON value per organization in the state Redis (``REDIS_URL``), written by
``start_backfill`` and every batch, read by the admin status endpoint. It holds counts, a
job id and timestamps only. Best effort: a Redis failure is logged and never fails the
backfill or the status read (the status then reports no progress). Only the latest job is
tracked; a batch of an older job does not overwrite it. The value expires after
``GRAPH_BACKFILL_PROGRESS_TTL_SECONDS`` so an abandoned job disappears by itself.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from app.application.realtime.publisher import state_redis
from app.core.config import settings
from app.core.logging import get_logger
from app.domains.graph.schemas.relation_admin import BackfillProgress

logger = get_logger("graph.relation_backfill_progress")


def _key(organization_id: UUID) -> str:
    return f"rudix:{settings.environment.value}:graph_backfill:{organization_id}:progress"


def _now() -> str:
    return datetime.now(UTC).isoformat()


async def _save(organization_id: UUID, value: dict[str, Any]) -> None:
    client = state_redis()
    if client is None:
        logger.warning(
            "graph.relation_backfill_progress.redis_unavailable",
            organization_id=str(organization_id),
        )
        return
    try:
        await client.set(
            _key(organization_id),
            json.dumps(value),
            ex=int(settings.graph_backfill_progress_ttl_seconds),
        )
    except Exception as exc:
        logger.warning(
            "graph.relation_backfill_progress.write_failed",
            organization_id=str(organization_id),
            error_type=type(exc).__name__,
        )


async def _load(organization_id: UUID) -> dict[str, Any] | None:
    client = state_redis()
    if client is None:
        return None
    try:
        raw = await client.get(_key(organization_id))
        value = json.loads(raw) if raw else None
    except Exception as exc:
        logger.warning(
            "graph.relation_backfill_progress.read_failed",
            organization_id=str(organization_id),
            error_type=type(exc).__name__,
        )
        return None
    return value if isinstance(value, dict) else None


async def record_backfill_started(
    organization_id: UUID, job_id: UUID, *, documents_total: int
) -> None:
    existing = await _load(organization_id)
    if existing is not None and existing.get("job_id") == str(job_id):
        return  # a fast worker batch already wrote progress; never lower it
    now = _now()
    await _save(
        organization_id,
        {
            "job_id": str(job_id),
            "status": "running",
            "documents_total": documents_total,
            "documents_processed": 0,
            "batches": 0,
            "started_at": now,
            "updated_at": now,
            "finished_at": None,
        },
    )


async def record_backfill_batch(
    organization_id: UUID, job_id: UUID, *, documents: int, finished: bool
) -> None:
    value = await _load(organization_id)
    if value is None or value.get("job_id") != str(job_id):
        return  # expired, or a newer job owns the progress
    now = _now()
    processed = int(value.get("documents_processed", 0)) + documents
    total = int(value.get("documents_total", 0))
    # Delivery is at least once: a redelivered batch can recount, so the value is approximate
    # and never exceeds the total counted at the start.
    value["documents_processed"] = min(processed, total) if total > 0 else processed
    value["batches"] = int(value.get("batches", 0)) + 1
    value["updated_at"] = now
    if finished:
        value["status"] = "completed"
        value["finished_at"] = now
    await _save(organization_id, value)


async def read_backfill_progress(organization_id: UUID) -> BackfillProgress | None:
    value = await _load(organization_id)
    if value is None:
        return None
    try:
        return BackfillProgress(**value)
    except Exception:
        return None  # an unreadable value is treated as no progress
