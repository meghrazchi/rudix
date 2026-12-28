"""What people do with their automations: preview, turn on, edit, pause, run, delete
(AU-05, AU-09). Every function takes the row of the caller only; others are a 404."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

from pydantic import ValidationError
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.automations.pausing import PAUSED_BY_USER, pause
from app.application.automations.planning import hand_out_and_publish, new_run
from app.auth.models import AuthenticatedPrincipal
from app.core.config import settings
from app.domains.admin.services.audit_service import AuditLogService
from app.domains.automations.errors import AutomationError
from app.domains.automations.recipes.base import Recipe, RecipeSettings
from app.domains.automations.recipes.registry import get_recipe, is_disabled
from app.domains.automations.repositories import automations, runs
from app.domains.automations.schemas.api import (
    AutomationOptions,
    CreateAutomationRequest,
    PreviewRequest,
    UpdateAutomationRequest,
)
from app.domains.automations.schemas.choices import GAP_MINUTES, Schedule
from app.domains.automations.services.budget import budget_of, lock_organization, used_in
from app.domains.automations.services.switches import organization_switch
from app.domains.automations.services.times import aware, next_time
from app.models.automation import (
    Automation,
    AutomationRun,
    AutomationRunKind,
    AutomationRunStatus,
    AutomationSeenDocument,
    AutomationStatus,
    AutomationTrigger,
)
from app.models.automation_result import (
    AutomationResult,
    AutomationResultKind,
)

_DAY_MINUTES = 1440
_audit = AuditLogService()


class Caller:
    """The signed-in person and where they act."""

    def __init__(self, principal: AuthenticatedPrincipal, request_id: str | None) -> None:
        self.principal = principal
        self.organization_id = UUID(str(principal.organization_id))
        self.user_id = UUID(principal.user_id)
        self.request_id = request_id


async def _record(
    session: AsyncSession, caller: Caller, row: Automation, action: str, **metadata: Any
) -> None:
    await _audit.record(
        session,
        organization_id=caller.organization_id,
        user_id=caller.user_id,
        action=f"automation.{action}",
        resource_type="automation",
        resource_id=row.id,
        request_id=caller.request_id,
        metadata={"recipe": row.recipe_key, **metadata},
    )


async def check_switch(session: AsyncSession, caller: Caller) -> None:
    code = await organization_switch(session, organization_id=caller.organization_id)
    if code is not None:
        raise AutomationError(
            "automations_disabled",
            "Automations are turned off for your organization",
            status_code=403,
            details={"reason": code},
        )


async def own(
    session: AsyncSession, caller: Caller, automation_id: UUID, *, lock: bool = False
) -> Automation:
    row = await automations.get(
        session,
        organization_id=caller.organization_id,
        automation_id=automation_id,
        lock=lock,
    )
    if row is None or row.owner_id != caller.user_id or row.status == AutomationStatus.draft.value:
        raise AutomationError("automation_not_found", "Automation not found", status_code=404)
    return row


def allowed_recipe(caller: Caller, key: str) -> Recipe:
    recipe = get_recipe(key)
    if recipe is None:
        raise AutomationError(
            "settings_invalid", "This automation does not exist", details={"field": "recipe_key"}
        )
    if is_disabled(key) or not any(recipe.allows(role) for role in caller.principal.roles):
        raise AutomationError(
            "recipe_not_allowed", "You cannot use this automation", status_code=403
        )
    return recipe


def parse_settings(recipe: Recipe, values: dict[str, Any]) -> RecipeSettings:
    try:
        return recipe.settings_model.model_validate(values)
    except ValidationError as exc:
        first = exc.errors()[0]
        field = ".".join(str(part) for part in first["loc"])
        code = "scope_empty" if field.startswith("scope") else "settings_invalid"
        raise AutomationError(
            code, "Please check the settings", details={"field": f"settings.{field}".rstrip(".")}
        ) from exc


def check_schedule(recipe: Recipe, schedule: Schedule) -> None:
    if schedule.kind not in recipe.schedules:
        raise AutomationError(
            "settings_invalid", "This time does not fit", details={"field": "schedule.kind"}
        )
    if schedule.trigger is AutomationTrigger.manual:
        return
    event = schedule.trigger is AutomationTrigger.event
    minutes = GAP_MINUTES[schedule.at_most] if event else _DAY_MINUTES
    if schedule.kind in ("weekly", "monthly", "monthly_first"):
        minutes = GAP_MINUTES["weekly"]
    if minutes < settings.automation_min_interval_minutes:
        raise AutomationError(
            "interval_too_short", "Please choose a longer time", details={"field": "schedule"}
        )


def _check_end(options: AutomationOptions, now: datetime) -> None:
    if options.ends_at is not None and options.ends_at <= now:
        raise AutomationError(
            "settings_invalid", "The end is in the past", details={"field": "options.ends_at"}
        )


async def _check_limits(session: AsyncSession, caller: Caller) -> None:
    """Under the organization lock, so two requests cannot both take the last place."""
    for scope, owner_id, maximum in (
        ("person", caller.user_id, settings.automation_max_active_per_user),
        ("organization", None, settings.automation_max_active_per_org),
    ):
        active = await automations.count_active(
            session, organization_id=caller.organization_id, owner_id=owner_id
        )
        if active >= maximum:
            raise AutomationError(
                "automation_limit_reached",
                "Pause one automation to add another",
                status_code=409,
                details={"limit": maximum, "scope": scope},
            )


def _apply_schedule(row: Automation, schedule: Schedule, now: datetime) -> None:
    row.trigger_type = schedule.trigger.value
    row.schedule = schedule.model_dump(mode="json")
    row.cron, row.timezone = schedule.cron, schedule.timezone
    if row.status == AutomationStatus.active.value:
        row.next_run_at = next_time(schedule, now, last_news_at=row.last_news_at)


def _apply_options(row: Automation, options: AutomationOptions) -> None:
    row.email_enabled = options.email
    row.notify_when_empty = options.notify_when_empty
    row.answer_language = options.answer_language
    row.ends_at, row.max_cost_usd = options.ends_at, options.max_cost_usd


# --- run now and preview ------------------------------------------------------------------


async def _start(
    session: AsyncSession, caller: Caller, row: Automation, recipe: Recipe, *, now: datetime
) -> AutomationRun:
    """A run somebody waits for. The caller holds the organization lock."""
    used = await runs.count_manual(
        session,
        organization_id=caller.organization_id,
        owner_id=caller.user_id,
        since=now - timedelta(hours=1),
    )
    if used >= settings.automation_manual_runs_per_hour:
        raise AutomationError(
            "rate_limited",
            "Too many tries. Please wait",
            status_code=429,
            details={"retry_after_seconds": 3600},
        )
    org = await lock_organization(session, organization_id=caller.organization_id)
    if recipe.uses_model and used_in(org, now) >= budget_of(org):
        raise AutomationError("budget_reached", "The monthly budget is used up", status_code=429)
    preview = row.status == AutomationStatus.draft.value
    run = new_run(
        row,
        kind=AutomationRunKind.preview if preview else AutomationRunKind.manual,
        tick_key=f"manual:{uuid4()}",
        planned_for=now,
    )
    session.add(run)
    await session.commit()
    await hand_out_and_publish(session, organization_id=caller.organization_id, now=now)
    await session.refresh(run)
    return run


async def preview(
    session: AsyncSession, caller: Caller, payload: PreviewRequest, *, now: datetime
) -> AutomationRun:
    """A real result that is not turned on. The draft is deleted after a day."""
    await check_switch(session, caller)
    recipe = allowed_recipe(caller, payload.recipe_key)
    chosen = parse_settings(recipe, payload.settings)
    await lock_organization(session, organization_id=caller.organization_id)
    row = Automation(
        organization_id=caller.organization_id,
        owner_id=caller.user_id,
        name="Preview",
        recipe_key=recipe.key,
        recipe_version=recipe.version,
        settings=chosen.model_dump(mode="json"),
        trigger_type=AutomationTrigger.manual.value,
        schedule=Schedule(kind="manual").model_dump(mode="json"),
        status=AutomationStatus.draft.value,
        answer_language=payload.answer_language,
        created_at=now,
    )
    session.add(row)
    await session.flush()
    return await _start(session, caller, row, recipe, now=now)


async def run_now(
    session: AsyncSession, caller: Caller, automation_id: UUID, *, now: datetime
) -> AutomationRun:
    await check_switch(session, caller)
    await lock_organization(session, organization_id=caller.organization_id)
    row = await own(session, caller, automation_id, lock=True)
    recipe = allowed_recipe(caller, row.recipe_key)
    if row.status != AutomationStatus.active.value:
        raise AutomationError("automation_paused", "Turn it on first", status_code=409)
    active = await runs.live_run_id(
        session, organization_id=caller.organization_id, automation_id=row.id
    )
    if active is not None:
        raise AutomationError(
            "run_active", "It is running now", status_code=409, details={"run_id": str(active)}
        )
    return await _start(session, caller, row, recipe, now=now)


async def own_run(
    session: AsyncSession, caller: Caller, run_id: UUID
) -> tuple[AutomationRun, UUID | None]:
    """A run of the caller, with its result."""
    row = (
        await session.execute(
            select(AutomationRun, AutomationResult.id)
            .join(Automation, Automation.id == AutomationRun.automation_id)
            .outerjoin(
                AutomationResult,
                (AutomationResult.run_id == AutomationRun.id)
                & (AutomationResult.owner_id == caller.user_id),
            )
            .where(
                AutomationRun.organization_id == caller.organization_id,
                AutomationRun.id == run_id,
                Automation.owner_id == caller.user_id,
            )
        )
    ).one_or_none()
    if row is None:
        raise AutomationError("run_not_found", "Run not found", status_code=404)
    return row[0], row[1]


# --- turn on, edit, pause, delete ---------------------------------------------------------


def request_hash(payload: CreateAutomationRequest) -> str:
    body = json.dumps(payload.model_dump(mode="json"), sort_keys=True)
    return hashlib.sha256(body.encode()).hexdigest()


async def _from_preview(
    session: AsyncSession,
    caller: Caller,
    payload: CreateAutomationRequest,
    chosen: dict[str, Any],
) -> tuple[Automation, AutomationResult, bool] | None:
    """The draft of the preview, if it was made with the same settings and has ended."""
    if payload.preview_run_id is None:
        return None
    found = (
        await session.execute(
            select(Automation, AutomationResult, AutomationRun.outcome_code)
            .join(AutomationRun, AutomationRun.automation_id == Automation.id)
            .join(AutomationResult, AutomationResult.run_id == AutomationRun.id)
            .where(
                Automation.organization_id == caller.organization_id,
                Automation.owner_id == caller.user_id,
                Automation.status == AutomationStatus.draft.value,
                AutomationRun.id == payload.preview_run_id,
                AutomationRun.status == AutomationRunStatus.finished.value,
            )
            .with_for_update(of=Automation)
        )
    ).one_or_none()
    if found is None:
        return None
    draft: Automation = found[0]
    same = (draft.recipe_key, draft.settings, draft.answer_language) == (
        payload.recipe_key,
        chosen,
        payload.options.answer_language,
    )
    return (draft, found[1], found[2] == "news") if same else None


async def create(
    session: AsyncSession,
    caller: Caller,
    payload: CreateAutomationRequest,
    *,
    key: str,
    now: datetime,
) -> tuple[Automation, bool]:
    """Save and turn on. The same key and body returns the first answer, ``False`` then."""
    await lock_organization(session, organization_id=caller.organization_id)
    digest = request_hash(payload)
    known = (
        await session.execute(
            select(Automation).where(
                Automation.organization_id == caller.organization_id,
                Automation.owner_id == caller.user_id,
                Automation.idempotency_key == key,
            )
        )
    ).scalar_one_or_none()
    if known is not None:
        if known.request_hash != digest:
            raise AutomationError(
                "idempotency_conflict", "This key was used for something else", status_code=409
            )
        return known, False
    await check_switch(session, caller)
    recipe = allowed_recipe(caller, payload.recipe_key)
    chosen = parse_settings(recipe, payload.settings).model_dump(mode="json")
    check_schedule(recipe, payload.schedule)
    _check_end(payload.options, now)
    await _check_limits(session, caller)

    previewed = await _from_preview(session, caller, payload, chosen)
    if previewed is not None:
        row, result, news = previewed
        kind = AutomationResultKind.news if news else AutomationResultKind.nothing_new
        result.kind = kind.value
        result.expires_at = now + timedelta(days=settings.automation_result_retention_days)
        result.notified_at = now  # the person has just seen it
    else:
        row = Automation(organization_id=caller.organization_id, owner_id=caller.user_id)
        session.add(row)
    row.name, row.recipe_key, row.recipe_version = payload.name, recipe.key, recipe.version
    row.settings, row.status = chosen, AutomationStatus.active.value
    row.idempotency_key, row.request_hash = key, digest
    _apply_options(row, payload.options)
    _apply_schedule(row, payload.schedule, now)
    await session.flush()
    await _record(session, caller, row, "created", schedule=payload.schedule.kind)
    await session.commit()
    return row, True


async def forget(session: AsyncSession, row: Automation) -> None:
    """Start again with an empty memory: other settings, or another owner."""
    row.last_success_at = row.last_news_at = row.last_fingerprint = None
    row.memory, row.failure_count = {}, 0
    await session.execute(
        delete(AutomationSeenDocument).where(AutomationSeenDocument.automation_id == row.id)
    )


async def update(
    session: AsyncSession,
    caller: Caller,
    automation_id: UUID,
    payload: UpdateAutomationRequest,
    *,
    now: datetime,
) -> Automation:
    row = await own(session, caller, automation_id, lock=True)
    if row.revision != payload.revision:
        raise AutomationError(
            "revision_conflict",
            "This was changed somewhere else",
            status_code=409,
            details={"revision": row.revision},
        )
    recipe = allowed_recipe(caller, row.recipe_key)
    changed = []
    if payload.name is not None and payload.name != row.name:
        row.name = payload.name
        changed.append("name")
    if payload.settings is not None:
        chosen = parse_settings(recipe, payload.settings).model_dump(mode="json")
        if chosen != row.settings:
            row.settings, row.recipe_version = chosen, recipe.version
            await forget(session, row)
            changed.append("settings")
    if payload.options is not None:
        if payload.options.ends_at != (aware(row.ends_at) if row.ends_at else None):
            _check_end(payload.options, now)
        _apply_options(row, payload.options)
        changed.append("options")
    if payload.schedule is not None:
        check_schedule(recipe, payload.schedule)
        _apply_schedule(row, payload.schedule, now)
        changed.append("schedule")
    if changed:
        row.revision += 1
        await _record(session, caller, row, "updated", fields=changed)
    await session.commit()
    return row


async def pause_own(
    session: AsyncSession, caller: Caller, automation_id: UUID, *, now: datetime
) -> Automation:
    row = await own(session, caller, automation_id, lock=True)
    await pause(
        session,
        row,
        reason=PAUSED_BY_USER,
        now=now,
        actor_id=caller.user_id,
        request_id=caller.request_id,
    )
    await session.commit()
    return row


async def resume(
    session: AsyncSession, caller: Caller, automation_id: UUID, *, now: datetime
) -> Automation:
    await lock_organization(session, organization_id=caller.organization_id)
    row = await own(session, caller, automation_id, lock=True)
    if row.status == AutomationStatus.active.value:
        await session.commit()
        return row
    await check_switch(session, caller)
    recipe = allowed_recipe(caller, row.recipe_key)
    if row.pause_reason == "paused_by_admin" and not _is_admin(caller):
        raise AutomationError("paused_by_admin", "An admin paused this automation", status_code=403)
    parse_settings(recipe, row.settings)
    schedule = Schedule.model_validate(row.schedule)
    check_schedule(recipe, schedule)
    if row.ends_at is not None and row.pause_reason == "ended":
        row.ends_at = None
    await _check_limits(session, caller)
    row.status, row.pause_reason, row.paused_at = AutomationStatus.active.value, None, None
    row.failure_count = 0
    row.next_run_at = next_time(schedule, now, last_news_at=row.last_news_at)
    await _record(session, caller, row, "resumed")
    await session.commit()
    return row


def _is_admin(caller: Caller) -> bool:
    return bool({"owner", "admin"} & set(caller.principal.roles))


async def remove(session: AsyncSession, caller: Caller, automation_id: UUID) -> None:
    """With all runs and results. Money it spent this month stays counted."""
    await lock_organization(session, organization_id=caller.organization_id)
    row = await own(session, caller, automation_id, lock=True)
    await _record(session, caller, row, "deleted")
    await session.execute(delete(Automation).where(Automation.id == row.id))
    await session.commit()
