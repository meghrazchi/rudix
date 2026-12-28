"""Delete finished agent runs past their organization's trace retention.

An organization sets ``retain_days`` with ``PATCH /admin/trace-retention``. The daily task
``agents.traces.purge`` then deletes its completed, failed and cancelled runs that ended
longer ago, with their steps, tool calls, approvals and share links. Organizations that never
saved a policy keep every run, like the other retention windows; active and waiting runs are
never deleted.

The settings of the retention purge apply: ``RETENTION_ENABLED`` stops it,
``RETENTION_DELETE_BATCH_SIZE`` (at most ``MAX_RUNS_PER_BATCH`` runs) and
``RETENTION_MAX_BATCHES_PER_RUN`` bound it. Every batch commits, the next task run continues
where this one stopped, and a rerun with nothing to delete does nothing.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from uuid import UUID

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.logging import get_logger
from app.core.maintenance_metrics import record_retention_rows_deleted
from app.domains.portability.services import org_lifecycle
from app.models.agent import (
    AgentApproval,
    AgentRun,
    AgentStep,
    AgentToolCall,
    AgentTraceRetentionPolicy,
    AgentTraceShareToken,
)
from app.models.enums import AgentRunStatus

# A run brings its steps and tool calls along, so a batch is smaller than for flat tables.
MAX_RUNS_PER_BATCH = 500

_FINISHED = (
    AgentRunStatus.completed.value,
    AgentRunStatus.failed.value,
    AgentRunStatus.cancelled.value,
)
# Children first, so nothing depends on the database cascading.
_CHILDREN = (AgentTraceShareToken, AgentApproval, AgentToolCall, AgentStep)

_logger = get_logger("events.maintenance")


async def _policies(session: AsyncSession) -> list[tuple[UUID, int]]:
    rows = await session.execute(
        select(AgentTraceRetentionPolicy.organization_id, AgentTraceRetentionPolicy.retain_days)
        .where(
            org_lifecycle.organization_is_active_clause(AgentTraceRetentionPolicy.organization_id)
        )
        .order_by(AgentTraceRetentionPolicy.organization_id)
    )
    return [(row[0], int(row[1])) for row in rows.all()]


async def _delete_batch(
    session: AsyncSession, *, organization_id: UUID, cutoff: datetime, limit: int
) -> int:
    ended_at = func.coalesce(AgentRun.completed_at, AgentRun.cancelled_at, AgentRun.created_at)
    run_ids = list(
        (
            await session.execute(
                select(AgentRun.id)
                .where(
                    AgentRun.organization_id == organization_id,
                    AgentRun.status.in_(_FINISHED),
                    ended_at < cutoff,
                )
                .order_by(ended_at, AgentRun.id)
                .limit(limit)
            )
        ).scalars()
    )
    if not run_ids:
        return 0
    for child in _CHILDREN:
        await session.execute(
            delete(child)
            .where(child.organization_id == organization_id, child.agent_run_id.in_(run_ids))
            .execution_options(synchronize_session=False)
        )
    await session.execute(
        delete(AgentRun)
        .where(AgentRun.organization_id == organization_id, AgentRun.id.in_(run_ids))
        .execution_options(synchronize_session=False)
    )
    return len(run_ids)


async def purge_expired_traces(session: AsyncSession, *, now: datetime) -> dict[str, int]:
    """Purge every organization with a stored policy; counts of runs and batches."""
    counts = {"runs_deleted": 0, "batches": 0, "organizations_purged": 0, "truncated": 0}
    if not settings.retention_enabled:
        _logger.info("agents.traces.purge_disabled")
        return counts
    limit = min(settings.retention_delete_batch_size, MAX_RUNS_PER_BATCH)
    policies = await _policies(session)
    await session.commit()
    for organization_id, retain_days in policies:
        deleted_here = 0
        cutoff = now - timedelta(days=retain_days)
        while counts["batches"] < settings.retention_max_batches_per_run:
            deleted = await _delete_batch(
                session, organization_id=organization_id, cutoff=cutoff, limit=limit
            )
            await session.commit()
            if deleted:
                counts["batches"] += 1
                deleted_here += deleted
                record_retention_rows_deleted(AgentRun.__tablename__, deleted)
            if deleted < limit:
                break
        else:
            counts["truncated"] = 1
        if deleted_here:
            counts["runs_deleted"] += deleted_here
            counts["organizations_purged"] += 1
            _logger.info(
                "agents.traces.organization_purged",
                organization_id=str(organization_id),
                runs_deleted=deleted_here,
                retain_days=retain_days,
            )
        if counts["truncated"]:
            break
    return counts
