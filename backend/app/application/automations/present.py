"""Rows to API answers (AU-05). Settings hold IDs and what the person typed, nothing else."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.application.automations.manage import Caller
from app.application.automations.results import visible_parts
from app.core.config import settings
from app.domains.automations.recipes.base import Recipe
from app.domains.automations.recipes.registry import all_recipes, is_disabled
from app.domains.automations.repositories import automations
from app.domains.automations.repositories import results as repository
from app.domains.automations.schemas.api import (
    AutomationLimits,
    AutomationOptions,
    AutomationRef,
    AutomationResponse,
    GalleryItem,
    ResultActions,
    ResultPart,
    ResultResponse,
    ResultSummary,
    RunResponse,
)
from app.domains.automations.schemas.choices import Schedule
from app.domains.automations.services.times import aware
from app.models.automation import Automation, AutomationRun
from app.models.automation_result import AutomationResult, AutomationResultRead


def automation_values(row: Automation, *, unused: bool = False) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "name": row.name,
        "recipe_key": row.recipe_key,
        "settings": row.settings,
        "schedule": Schedule.model_validate(row.schedule),
        "options": AutomationOptions(
            email=row.email_enabled,
            notify_when_empty=row.notify_when_empty,
            answer_language=row.answer_language,  # type: ignore[arg-type]
            ends_at=aware(row.ends_at) if row.ends_at else None,
            max_cost_usd=row.max_cost_usd,
        ),
        "status": row.status,
        "pause_reason": row.pause_reason,
        "next_run_at": row.next_run_at,
        "last_run_at": row.last_run_at,
        "last_news_at": row.last_news_at,
        "last_outcome": row.last_outcome_code,
        "revision": row.revision,
        "created_at": row.created_at,
        "unused": unused,
    }


def automation(row: Automation, *, unused: bool = False) -> AutomationResponse:
    return AutomationResponse(**automation_values(row, unused=unused))


async def limits(session: AsyncSession, caller: Caller) -> AutomationLimits:
    active = await automations.count_active(
        session, organization_id=caller.organization_id, owner_id=caller.user_id
    )
    return AutomationLimits(active=active, maximum=settings.automation_max_active_per_user)


def run(row: AutomationRun, result_id: UUID | None = None) -> RunResponse:
    return RunResponse(
        id=str(row.id),
        automation_id=str(row.automation_id),
        kind=row.kind,
        status=row.status,
        outcome=row.outcome_code,
        retry_at=row.retry_at,
        result_id=str(result_id) if result_id else None,
    )


def _gallery_item(recipe: Recipe) -> GalleryItem:
    fields = recipe.settings_model.model_fields
    return GalleryItem(
        recipe_key=recipe.key,
        schedules=list(recipe.schedules),
        default_schedule=recipe.default_schedule,
        default_settings={
            name: _json(field.get_default(call_default_factory=True))
            for name, field in fields.items()
            if not field.is_required()
        },
        required=[name for name, field in fields.items() if field.is_required()],
        cost="low" if recipe.uses_model else "none",
    )


def _json(value: Any) -> Any:
    return value.model_dump(mode="json") if hasattr(value, "model_dump") else value


def gallery(caller: Caller) -> list[GalleryItem]:
    """Recipes this person may use."""
    return [
        _gallery_item(recipe)
        for recipe in all_recipes()
        if not is_disabled(recipe.key)
        and any(recipe.allows(role) for role in caller.principal.roles)
    ]


def _summary(
    result: AutomationResult, row: Automation, read: AutomationResultRead | None
) -> dict[str, Any]:
    return {
        "id": str(result.id),
        "automation": AutomationRef(id=str(row.id), name=row.name, recipe_key=row.recipe_key),
        "kind": result.kind,
        "created_at": result.created_at,
        "late": result.late,
        "counts": result.summary_counts,
        "read": read is not None,
    }


async def result_summaries(
    session: AsyncSession, caller: Caller, rows: list[tuple[AutomationResult, Automation]]
) -> list[ResultSummary]:
    reads = await repository.reads(
        session, user_id=caller.user_id, result_ids=[result.id for result, _ in rows]
    )
    return [ResultSummary(**_summary(result, row, reads.get(result.id))) for result, row in rows]


async def result_detail(
    session: AsyncSession, caller: Caller, result: AutomationResult, row: Automation
) -> ResultResponse:
    """Parts the reader may see now; everything else is one ``hidden`` part at the end."""
    visible = await visible_parts(
        session, principal=caller.principal, result=result, automation=row
    )
    read = (await repository.reads(session, user_id=caller.user_id, result_ids=[result.id])).get(
        result.id
    )
    parts = [ResultPart(**part) for part in visible.parts]
    if visible.hidden:
        parts.append(ResultPart(type="hidden"))
    preview = row.status == "draft"
    return ResultResponse(
        **_summary(result, row, read),
        parts=parts,
        rating=read.rating if read is not None else None,
        can=ResultActions(
            rate=not preview, follow_up=bool(visible.parts) and not preview, edit=not preview
        ),
    )
