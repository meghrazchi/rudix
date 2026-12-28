"""Daily clean up of automations (AU-02).

These tables hold content, so the retention is on by default. The newest result of an
automation stays while the automation exists: a person who opens it after a long pause sees
the last thing it found, still behind the read check.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.core.config import settings
from app.core.logging import get_logger
from app.db.session import maintenance_session
from app.models.automation import (
    LIVE_RUN_STATUSES,
    Automation,
    AutomationRun,
    AutomationStatus,
)
from app.models.automation_result import AutomationResult, AutomationResultKind

_BATCH = 500
# Pause reasons of an automation that has nobody who can turn it on again.
OWNER_GONE = ("owner_not_allowed", "owner_left")

logger = get_logger("automations.retention")


async def _delete(session: AsyncSession, model: Any, ids: list[UUID]) -> int:
    if ids:
        await session.execute(delete(model).where(model.id.in_(ids)))
        await session.commit()
    return len(ids)


async def _in_batches(session: AsyncSession, model: Any, query: Any) -> int:
    total = 0
    while True:
        ids = list((await session.execute(query.limit(_BATCH))).scalars().all())
        total += await _delete(session, model, ids)
        if len(ids) < _BATCH:
            return total


async def purge(
    *, now: datetime | None = None, session_factory: Callable[[], Any] | None = None
) -> dict[str, int]:
    """Delete what is past its time, in batches, across organizations. Counts only."""
    current = now or datetime.now(tz=UTC)
    newer = aliased(AutomationResult)
    newest_kept = (
        select(newer.id)
        .where(
            newer.automation_id == AutomationResult.automation_id,
            newer.kind != AutomationResultKind.preview.value,
            newer.created_at > AutomationResult.created_at,
        )
        .exists()
    )
    results = select(AutomationResult.id).where(
        AutomationResult.expires_at <= current,
        (AutomationResult.kind == AutomationResultKind.preview.value) | newest_kept,
    )
    runs = select(AutomationRun.id).where(
        AutomationRun.created_at
        <= current - timedelta(days=settings.automation_run_retention_days),
        AutomationRun.status.not_in(LIVE_RUN_STATUSES),
        # Deleting a run deletes its result: a run whose result is kept is kept as well.
        ~select(AutomationResult.id).where(AutomationResult.run_id == AutomationRun.id).exists(),
    )
    drafts = select(Automation.id).where(
        Automation.status == AutomationStatus.draft.value,
        Automation.created_at
        <= current - timedelta(hours=settings.automation_preview_retention_hours),
    )
    orphans = select(Automation.id).where(
        Automation.status == AutomationStatus.paused.value,
        Automation.pause_reason.in_(OWNER_GONE),
        Automation.paused_at <= current - timedelta(days=settings.automation_orphan_retention_days),
    )
    async with (session_factory or maintenance_session)() as session:
        counts = {
            "results": await _in_batches(session, AutomationResult, results),
            "drafts": await _in_batches(session, Automation, drafts),
            "orphans": await _in_batches(session, Automation, orphans),
            "runs": await _in_batches(session, AutomationRun, runs),
        }
    logger.info("automations.retention.purged", **counts)
    return counts
