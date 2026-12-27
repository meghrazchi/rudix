"""Move event automations forward when documents or sources change (AU-03).

The transaction that makes the change adds one outbox row per organization, reason, and time
window. Any number of changes inside a window are one row, so a sync of 5,000 files adds a
few. The row is sent when the window ends; the task then sets the next check of the matching
automations to now, never closer to the last run or the last news than allowed. An event that
gets lost is found by the daily safety check.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.application import outbox
from app.application.graph.relation_events import window_end
from app.core.config import settings
from app.core.logging import get_logger
from app.db import session as db_session
from app.db.tenant_context import tenant_context_scope
from app.domains.automations.recipes.registry import all_recipes
from app.domains.automations.repositories import automations
from app.domains.automations.schemas.choices import Schedule
from app.domains.automations.services.switches import organization_switch
from app.domains.automations.services.times import aware, news_gap
from app.models.automation import Automation, AutomationStatus

WAKE_TASK = "automations.wake"
DOCUMENTS, SOURCES = "documents", "sources"

logger = get_logger("automations.waking")


def _recipes(reason: str) -> list[str]:
    return [recipe.key for recipe in all_recipes() if reason in recipe.wake_on]


async def request_wake(
    session: AsyncSession, *, organization_id: UUID, reason: str, now: datetime | None = None
) -> bool:
    """Add the wake row in the caller's transaction, right before its commit: a second
    transaction of the same window waits for the first one."""
    if not await automations.has_event_automation(
        session, organization_id=organization_id, recipe_keys=_recipes(reason)
    ) or await organization_switch(session, organization_id=organization_id):
        return False
    seconds = max(1, settings.automation_event_debounce_seconds)
    window, available_at = window_end(now or datetime.now(tz=UTC), seconds)
    added = await outbox.enqueue(
        session,
        organization_id=organization_id,
        task_name=WAKE_TASK,
        kwargs={"organization_id": str(organization_id), "reason": reason},
        queue=settings.celery_queue_automations,
        dedupe_key=f"automations:wake:{organization_id}:{reason}:{seconds}:{window}",
        available_at=available_at,
    )
    return added is not None


def _earliest(row: Automation, now: datetime) -> datetime:
    earliest = now
    if row.last_run_at is not None:
        gap = timedelta(minutes=settings.automation_min_interval_minutes)
        earliest = max(earliest, aware(row.last_run_at) + gap)
    if row.last_news_at is not None:
        gap = news_gap(Schedule.model_validate(row.schedule))
        earliest = max(earliest, aware(row.last_news_at) + gap)
    return earliest


async def wake(
    *,
    organization_id: UUID,
    reason: str,
    now: datetime | None = None,
    session_factory: Callable[[], Any] | None = None,
) -> int:
    """Repeating it is harmless: a check only ever moves forward to the same time."""
    current = now or datetime.now(tz=UTC)
    moved = 0
    with tenant_context_scope(organization_id):
        async with (session_factory or db_session.SessionLocal)() as session:
            for row in await automations.list_event_automations(
                session, organization_id=organization_id, recipe_keys=_recipes(reason)
            ):
                earliest = _earliest(row, current)
                if row.next_run_at is not None and aware(row.next_run_at) <= earliest:
                    continue
                moved += await automations.patch(
                    session,
                    organization_id=organization_id,
                    automation_id=row.id,
                    values={"next_run_at": earliest},
                    expected={
                        "next_run_at": row.next_run_at,
                        "status": AutomationStatus.active.value,
                    },
                )
            await session.commit()
    logger.info(
        "automations.woken", organization_id=str(organization_id), reason=reason, moved=moved
    )
    return moved
