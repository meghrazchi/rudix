"""Claim planned times and hand out waiting runs (AU-03).

A planned time is claimed by moving ``next_run_at`` from its old value to the next one, in the
transaction that writes the run. Two polls or a repeated message therefore make one run. Runs
wait as ``queued`` until ``retry_at``; the poll and every finished run hand out the next ones,
as many as the organization and each person may have at a time.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.application import outbox
from app.application.automations.pausing import pause
from app.core.config import settings
from app.core.logging import get_logger
from app.domains.automations.recipes.registry import get_recipe
from app.domains.automations.repositories import automations, runs
from app.domains.automations.schemas.choices import Schedule
from app.domains.automations.services.budget import lock_organization
from app.domains.automations.services.switches import stopped_by
from app.domains.automations.services.times import aware, is_missed, next_time, start_delay
from app.models.automation import (
    Automation,
    AutomationRun,
    AutomationRunKind,
    AutomationRunStatus,
    AutomationStatus,
    AutomationTrigger,
)

EXECUTE_TASK = "automations.run.execute"
# A run that was sent but never started is sent again after this time (a lost message).
RESEND_AFTER = timedelta(minutes=5)
_LOOK_AHEAD = 50

logger = get_logger("automations.planning")


def snapshot(automation: Automation) -> dict[str, Any]:
    """What the run worked with, for "why did it do this"."""
    return {
        "settings": automation.settings,
        "schedule": automation.schedule,
        "answer_language": automation.answer_language,
    }


def new_run(
    automation: Automation,
    *,
    kind: AutomationRunKind,
    tick_key: str,
    planned_for: datetime,
    retry_at: datetime | None = None,
) -> AutomationRun:
    return AutomationRun(
        organization_id=automation.organization_id,
        automation_id=automation.id,
        tick_key=tick_key,
        kind=kind.value,
        planned_for=planned_for,
        retry_at=retry_at or planned_for,
        settings_snapshot=snapshot(automation),
        revision=automation.revision,
        recipe_version=automation.recipe_version,
    )


def _skipped(automation: Automation, due: datetime, now: datetime, code: str) -> AutomationRun:
    run = new_run(
        automation,
        kind=AutomationRunKind(automation.trigger_type),
        tick_key=due.isoformat(),
        planned_for=due,
    )
    run.status, run.outcome_code = AutomationRunStatus.skipped.value, code
    run.retry_at, run.finished_at = None, now
    return run


async def claim_due(
    session: AsyncSession, *, organization_id: UUID, automation_id: UUID, now: datetime
) -> str:
    """Claim the planned time of one automation. Returns what happened, for counting."""
    # The same lock as "Run now", so a planned and a manual run never overlap.
    await lock_organization(session, organization_id=organization_id)
    row = await automations.get(
        session, organization_id=organization_id, automation_id=automation_id
    )
    if row is None or row.status != AutomationStatus.active.value or row.next_run_at is None:
        return "not_due"
    due = aware(row.next_run_at)
    if due > now:
        return "not_due"
    schedule = Schedule.model_validate(row.schedule)
    ended = row.ends_at is not None and aware(row.ends_at) <= now
    following = next_time(schedule, now, last_news_at=row.last_news_at)
    claimed = await automations.patch(
        session,
        organization_id=organization_id,
        automation_id=automation_id,
        values={"next_run_at": following},
        expected={"next_run_at": row.next_run_at, "status": AutomationStatus.active.value},
    )
    if not claimed:
        await session.rollback()
        return "not_due"
    if ended:
        await session.refresh(row)
        await pause(session, row, reason="ended", now=now)
        await session.commit()
        return "ended"
    recipe = get_recipe(row.recipe_key)
    if recipe is None or await stopped_by(
        session, organization_id=organization_id, recipe_key=row.recipe_key
    ):
        # Turned off: the next normal time counts, nothing is caught up later.
        await session.commit()
        return "stopped"
    if await runs.live_run_id(
        session, organization_id=organization_id, automation_id=automation_id
    ):
        if row.trigger_type == AutomationTrigger.event.value:
            # Something changed while it worked: look again soon, not in a day.
            await automations.patch(
                session,
                organization_id=organization_id,
                automation_id=automation_id,
                values={"next_run_at": now + RESEND_AFTER},
            )
            await session.commit()
            return "previous_active"
        session.add(_skipped(row, due, now, "previous_active"))
        await session.commit()
        return "previous_active"
    if not recipe.catch_up and is_missed(schedule, due, now):
        session.add(_skipped(row, due, now, "missed"))
        await session.commit()
        return "missed"
    delay = timedelta(0)
    if row.trigger_type == AutomationTrigger.schedule.value:
        delay = start_delay(row.id, settings.automation_start_spread_seconds)
    run = new_run(
        row,
        kind=AutomationRunKind(row.trigger_type),
        tick_key=due.isoformat(),
        planned_for=due,
        retry_at=max(now, due + delay),
    )
    session.add(run)
    await session.commit()
    return "claimed"


async def hand_out(session: AsyncSession, *, organization_id: UUID, now: datetime) -> int:
    """Send waiting runs of one organization to the workers, as far as its limits allow.

    The caller commits and then calls ``outbox.publish_after_commit``."""
    await lock_organization(session, organization_id=organization_id)
    running = await runs.running_owners(session, organization_id=organization_id)
    free = settings.automation_org_concurrency - len(running)
    if free <= 0:
        return 0
    load: dict[UUID | None, int] = {}
    for owner_id in running:
        load[owner_id] = load.get(owner_id, 0) + 1
    sent = 0
    for run, owner_id in await runs.list_waiting(
        session, organization_id=organization_id, now=now, limit=_LOOK_AHEAD
    ):
        if load.get(owner_id, 0) >= settings.automation_user_concurrency:
            continue
        load[owner_id] = load.get(owner_id, 0) + 1
        run.retry_at = now + RESEND_AFTER
        await outbox.enqueue(
            session,
            organization_id=organization_id,
            task_name=EXECUTE_TASK,
            kwargs={"run_id": str(run.id), "organization_id": str(organization_id)},
            queue=settings.celery_queue_automations,
        )
        sent += 1
        if sent >= free:
            break
    return sent


async def hand_out_and_publish(
    session: AsyncSession, *, organization_id: UUID, now: datetime | None = None
) -> int:
    sent = await hand_out(session, organization_id=organization_id, now=now or datetime.now(tz=UTC))
    await session.commit()
    await outbox.publish_after_commit(session)
    return sent
