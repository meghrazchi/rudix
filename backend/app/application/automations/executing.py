"""Run one automation (AU-03).

1. Take the lease of a queued run, within the limits of organization and person.
2. Check switches, owner, role, and settings against the database.
3. Let the recipe read and, if something is new, ask a model. Nothing is saved meanwhile.
4. Check again and save the result, the memory, and the cost in one transaction, only if the
   lease is still this worker's (``saving.py``).

A crash before step 4 saves nothing; the lease ends and the run starts again.
"""

from __future__ import annotations

import asyncio
import random
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from time import perf_counter
from typing import Any
from uuid import UUID, uuid4

from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.automations import planning, saving
from app.application.automations.spending import Spending
from app.application.automations.tools import build_tools
from app.application.chat.pipeline.errors import ChatPipelineError
from app.core.config import settings
from app.core.logging import get_logger
from app.db import session as db_session
from app.db.tenant_context import tenant_context_scope
from app.domains.automations.errors import LeaseLost, RunFailed, RunStopped
from app.domains.automations.recipes.base import Outcome, Recipe, RunContext
from app.domains.automations.recipes.registry import get_recipe
from app.domains.automations.repositories import automations, runs
from app.domains.automations.services.budget import lock_organization, run_limit
from app.domains.automations.services.owner import Owner, load_owner
from app.domains.automations.services.switches import stopped_by
from app.domains.automations.services.times import aware
from app.models.automation import (
    Automation,
    AutomationRunKind,
    AutomationRunStatus,
    AutomationStatus,
)

RETRY_MINUTES = (5, 15, 45)
# How long a run waits that found the limits reached between hand-out and start.
_WAIT = timedelta(seconds=30)

logger = get_logger("automations.executing")


def _default_factory() -> Any:
    return db_session.SessionLocal()


@dataclass
class Clock:
    """Read at call time, so tests set the time."""

    now: Callable[[], datetime] = lambda: datetime.now(tz=UTC)


clock = Clock()


@dataclass(frozen=True)
class Job:
    """Plain values of a claimed run; no database row is kept while the recipe works."""

    run_id: UUID
    organization_id: UUID
    lease: str
    kind: AutomationRunKind
    automation: Automation
    recipe: Recipe
    owner: Owner
    settings: Any
    now: datetime
    attempt: int


async def take_lease(
    session: AsyncSession, *, organization_id: UUID, run_id: UUID, lease: str, now: datetime
) -> bool:
    """``queued`` to ``running`` for this worker, if the limits still allow it."""
    await lock_organization(session, organization_id=organization_id)
    run = await runs.get(session, organization_id=organization_id, run_id=run_id, lock=True)
    if run is None or run.status != AutomationRunStatus.queued.value:
        await session.rollback()
        return False
    automation = await automations.get(
        session, organization_id=organization_id, automation_id=run.automation_id
    )
    assert automation is not None  # a run cannot outlive its automation
    running = await runs.running_owners(session, organization_id=organization_id)
    if (
        len(running) >= settings.automation_org_concurrency
        or running.count(automation.owner_id) >= settings.automation_user_concurrency
    ):
        run.retry_at = now + _WAIT
        await session.commit()
        return False
    run.status = AutomationRunStatus.running.value
    run.attempt += 1
    # It works with the settings as they are now, also when they were edited while it waited.
    run.revision, run.settings_snapshot = automation.revision, planning.snapshot(automation)
    run.lease_owner = lease
    run.lease_expires_at = now + timedelta(seconds=settings.automation_lease_seconds)
    run.retry_at = None
    run.started_at = run.started_at or now
    await session.commit()
    return True


async def check(
    session: AsyncSession, *, automation: Automation, preview: bool
) -> tuple[Recipe, Owner]:
    """Switches, state, owner, and role as they are now. Raises when the run must not go on."""
    stopped = await stopped_by(
        session, organization_id=automation.organization_id, recipe_key=automation.recipe_key
    )
    if stopped is not None:
        raise RunStopped(stopped, status=AutomationRunStatus.cancelled.value)
    expected = AutomationStatus.draft if preview else AutomationStatus.active
    if automation.status != expected.value:
        raise RunStopped("not_active", status=AutomationRunStatus.cancelled.value)
    owner = await load_owner(
        session, organization_id=automation.organization_id, owner_id=automation.owner_id
    )
    if owner is None:
        raise RunStopped("owner_not_allowed", pause=True)
    recipe = get_recipe(automation.recipe_key)
    if recipe is None:
        raise RunStopped("recipe_unknown", status=AutomationRunStatus.cancelled.value)
    if not recipe.allows(owner.role):
        raise RunStopped("recipe_not_allowed", pause=True)
    return recipe, owner


async def _load(session: AsyncSession, *, organization_id: UUID, run_id: UUID, lease: str) -> Job:
    run = await runs.get(session, organization_id=organization_id, run_id=run_id)
    if run is None or run.lease_owner != lease:
        raise LeaseLost
    automation = await automations.get(
        session, organization_id=organization_id, automation_id=run.automation_id
    )
    assert automation is not None
    kind = AutomationRunKind(run.kind)
    recipe, owner = await check(
        session, automation=automation, preview=kind is AutomationRunKind.preview
    )
    try:
        chosen = recipe.settings_model.model_validate(automation.settings)
    except ValidationError as exc:
        raise RunStopped("settings_invalid", pause=True) from exc
    return Job(
        run_id=run_id,
        organization_id=organization_id,
        lease=lease,
        kind=kind,
        automation=automation,
        recipe=recipe,
        owner=owner,
        settings=chosen,
        now=clock.now(),
        attempt=run.attempt,
    )


def _failure(exc: Exception) -> RunFailed:
    """A safe code, and whether trying again can help."""
    if isinstance(exc, RunFailed):
        return exc
    if isinstance(exc, TimeoutError):
        return RunFailed("timeout")
    if isinstance(exc, ChatPipelineError):
        return RunFailed(exc.code[:40], retry=exc.status_code >= 500)
    if isinstance(exc, ValidationError):
        return RunFailed("internal_error", retry=False)
    return RunFailed("internal_error")


async def _work(job: Job, spending: Spending, sessions: Callable[[], Any]) -> Outcome:
    row = job.automation
    preview = job.kind is AutomationRunKind.preview
    context = RunContext(
        organization_id=job.organization_id,
        owner_id=job.owner.user_id,
        principal=job.owner.principal,
        settings=job.settings,
        timezone=row.timezone,
        now=job.now,
        since=aware(row.last_success_at) if row.last_success_at and not preview else None,
        memory={} if preview else dict(row.memory or {}),
        last_fingerprint=None if preview else row.last_fingerprint,
        automation_id=row.id,
        preview=preview,
        sessions=sessions,
        tools=build_tools(
            principal=job.owner.principal,
            automation_id=row.id,
            run_id=job.run_id,
            answer_language=row.answer_language,
            spending=spending,
            session_factory=sessions,
        ),
    )
    async with asyncio.timeout(settings.automation_run_timeout_seconds):
        return await job.recipe.run(context)


def retry_time(attempt: int, now: datetime) -> datetime:
    minutes = RETRY_MINUTES[min(attempt, len(RETRY_MINUTES)) - 1]
    return now + timedelta(minutes=minutes, seconds=random.uniform(0, 60))


async def execute(
    *,
    run_id: UUID,
    organization_id: UUID,
    session_factory: Callable[[], Any] | None = None,
) -> str:
    """The body of ``automations.run.execute``. Returns the outcome code."""
    sessions = session_factory or _default_factory
    lease = str(uuid4())
    started = perf_counter()
    with tenant_context_scope(organization_id):
        async with sessions() as session:
            if not await take_lease(
                session,
                organization_id=organization_id,
                run_id=run_id,
                lease=lease,
                now=clock.now(),
            ):
                return "not_started"
        spending = Spending(
            organization_id=organization_id, run_id=run_id, lease=lease, sessions=sessions
        )
        end = saving.RunEnd(
            run_id=run_id, organization_id=organization_id, lease=lease, spending=spending
        )
        try:
            async with sessions() as session:
                job = await _load(
                    session, organization_id=organization_id, run_id=run_id, lease=lease
                )
            spending.limit_usd = run_limit(job.automation.max_cost_usd)
            outcome = await _work(job, spending, sessions)
            async with sessions() as session:
                code = await saving.save_outcome(
                    session, end, outcome=outcome, now=clock.now(), check=check
                )
        except LeaseLost:
            code = "lease_lost"
        except RunStopped as exc:
            async with sessions() as session:
                code = await saving.save_stop(session, end, stop=exc, now=clock.now())
        except Exception as exc:
            failure = _failure(exc)
            logger.warning(
                "automations.run.failed",
                run_id=str(run_id),
                organization_id=str(organization_id),
                code=failure.code,
                error_type=type(exc).__name__,
            )
            async with sessions() as session:
                code = await saving.save_failure(
                    session, end, failure=failure, now=clock.now(), retry_at=retry_time
                )
        async with sessions() as session:
            await planning.hand_out_and_publish(
                session, organization_id=organization_id, now=clock.now()
            )
    logger.info(
        "automations.run.ended",
        run_id=str(run_id),
        organization_id=str(organization_id),
        outcome=code,
        duration_ms=int((perf_counter() - started) * 1000),
        model_calls=spending.calls,
    )
    return code
