"""Try a failed workflow run again, from the step that failed.

The run keeps its id and its finished steps: the worker restores their results and never
runs, or pays for, them a second time (``runtime_resume``). Only runs with a
``workflow_type`` qualify, because all of their steps are read-only.

The number of retries is kept in the run's ``request_snapshot``: every other field is
rewritten when a run ends.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.application import outbox
from app.application.agents.run_submission import EXECUTE_TASK
from app.auth.models import AuthenticatedPrincipal
from app.core.config import settings
from app.core.logging import get_logger
from app.domains.agents.repositories import AgentRunWorkerRepository
from app.domains.agents.services.run_stream import buffer_key
from app.models.agent import AgentRun
from app.models.enums import AgentRunStatus

MAX_RETRIES = 3
# The same input would end the same way; the person has to start a changed task.
FINAL_ERRORS = frozenset({"budget_exceeded", "prompt_injection_blocked", "validation_failed"})

_logger = get_logger("agent.retry")
_worker_repository = AgentRunWorkerRepository()


def workflow_type_of(run: AgentRun) -> str | None:
    request = (run.request_snapshot or {}).get("request")
    value = request.get("workflow_type") if isinstance(request, dict) else None
    return value if isinstance(value, str) else None


def retries_of(run: AgentRun) -> int:
    value = (run.request_snapshot or {}).get("retries")
    return value if isinstance(value, int) else 0


def can_retry(run: AgentRun, principal: AuthenticatedPrincipal) -> bool:
    """Only the person who started the run: it runs with their access."""
    return (
        run.status == AgentRunStatus.failed.value
        and str(run.user_id) == principal.user_id
        and workflow_type_of(run) is not None
        and (run.error_details_json or {}).get("code") not in FINAL_ERRORS
        and retries_of(run) < MAX_RETRIES
    )


async def queue_retry(session: AsyncSession, *, run: AgentRun) -> bool:
    """Queue the run again in the caller's transaction; ``False`` when another request did."""
    number = retries_of(run) + 1
    queued = await _worker_repository.requeue_failed(
        session,
        run_id=run.id,
        organization_id=run.organization_id,
        snapshot={**(run.request_snapshot or {}), "retries": number},
        now=datetime.now(tz=UTC),
    )
    if not queued:
        return False
    await outbox.enqueue(
        session,
        organization_id=run.organization_id,
        task_name=EXECUTE_TASK,
        kwargs={"run_id": str(run.id), "organization_id": str(run.organization_id)},
        queue=settings.celery_queue_agents,
        dedupe_key=f"{EXECUTE_TASK}:{run.id}:retry:{number}",
    )
    return True


async def forget_events(redis: Any, *, organization_id: UUID, run_id: UUID) -> None:
    """Drop the buffered events of the failed attempt: a replay would end at its last one.
    Event ids go on counting, so a client that reconnects misses nothing."""
    if redis is None:
        return
    try:
        await redis.delete(buffer_key(organization_id, run_id))
    except Exception as exc:
        _logger.warning("agent.retry.events_kept", run_id=str(run_id), error=exc.__class__.__name__)
