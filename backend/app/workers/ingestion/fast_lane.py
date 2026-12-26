"""Which stage a finished stage message continues with, instead of publishing it.

With one message per stage, a queue full of documents is worked off breadth first: every
document is extracted before the first one is embedded, and even a small document waits in the
queue seven times. ``INGEST_FAST_LANE`` lets the message that finished a stage run the next one
in the same task. Stage rows, leases, artifacts, claims, and heartbeats are the same as
between messages, so a redelivered message skips the completed stages and takes over the one
it was running (its own message id holds the lease).

A stage is published as its own message when any of these is true:

- it is a graph stage: those fail on their own, without failing the document;
- it routes to another queue (a separate embedding queue);
- its engine is not ``python`` (the docproc time budget is per task);
- it is ``embed`` and the document has more than ``INGEST_FAST_LANE_MAX_CHUNKS`` embeddable
  chunks, so a large document goes back into the queue and lets others pass;
- the task used half of its soft time limit.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from app.core.config import settings
from app.core.metrics_ingest import record_stage_handoff
from app.workers.ingestion.stages.base import StageName
from app.workers.ingestion.store import RUNNING, StageRecord

_GRAPH_STAGES = (StageName.graph_extract, StageName.graph_relations)

CONTINUED = "continued"
PUBLISHED = "published"


def _queue(task_name: str) -> str | None:
    from app.workers.celery_app import TASK_ROUTES

    return (TASK_ROUTES.get(task_name) or {}).get("queue")


def _task_name(stage: StageName) -> str:
    from app.workers.ingestion import tasks

    return str(tasks.STAGE_TASKS[stage].name)


def _soft_limit(task_name: str) -> int:
    limit = settings.celery_task_time_limits.get(task_name)
    return limit.soft if limit is not None else settings.celery_task_default_soft_time_limit


def _on_python(stage: StageName) -> bool:
    if stage == StageName.clean_detect:
        return settings.ingest_clean_engine == "python"
    if stage == StageName.chunk:
        return settings.ingest_chunk_engine == "python"
    return True


def continues(
    following: StageName,
    *,
    task_name: str,
    metrics: dict[str, dict[str, Any]],
    elapsed_seconds: float,
) -> bool:
    """True when the task that finished the stage before ``following`` runs it too."""
    if not settings.ingest_fast_lane or following in _GRAPH_STAGES or not _on_python(following):
        return False
    if _queue(_task_name(following)) != _queue(task_name):
        return False
    if elapsed_seconds >= _soft_limit(task_name) / 2:
        return False
    if following == StageName.embed:
        chunks = int(metrics.get(StageName.chunk, {}).get("embeddable_count", 0))
        return chunks <= settings.ingest_fast_lane_max_chunks
    return True


def held_by_message(records: Mapping[str, StageRecord], message_id: str) -> bool:
    """True when a stage of the run is leased by this message: a redelivery after its worker
    died in a later stage than its own. Whatever the settings are now, it must go on to that
    stage itself, because no other message can lease it before the lease expires."""
    return any(
        record.status == RUNNING and record.owner_task_id == message_id
        for record in records.values()
    )


def note_handoff(stage: StageName, *, continued: bool) -> None:
    record_stage_handoff(str(stage), CONTINUED if continued else PUBLISHED)
