"""Turn a sentence a person typed into a filled card (AU-09). Saves nothing.

First a word check without a model, then one small call. Its reply only fills the fields of
the card: the server checks each one, looks up the place among the sources the person may
see, and the person confirms. Text of documents or answers never comes here.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.automations.manage import Caller, check_switch
from app.application.automations.utility_call import (
    call_utility,
    record_utility_usage,
    utility_profile,
)
from app.core.logging import get_logger
from app.domains.automations.recipes.base import Recipe
from app.domains.automations.recipes.registry import all_recipes, get_recipe, is_disabled
from app.domains.automations.schemas.api import Draft, DraftRequest, DraftResponse
from app.domains.automations.schemas.choices import Schedule
from app.domains.automations.services.budget import budget_of, charge, lock_organization, used_in
from app.domains.automations.services.request_words import asks_for_automation
from app.domains.chat.services.untrusted_context import (
    neutralise_markers,
    new_context_boundary,
    wrap_context,
)
from app.domains.collections.repositories.collections import CollectionRepository
from app.domains.quota.schemas.quota_schemas import QuotaType
from app.domains.quota.services.quota_service import check_quota
from app.models.connector import ConnectorConnection
from app.models.enums import ConnectorConnectionStatus

REPEAT = "repeat_question"
_NAME_CHARS = 60
_MAX_PLACES = 200
_SCHEDULE_FIELDS = ("kind", "time", "weekday", "day", "at_most")
# What each recipe takes from the reply, besides the place.
_FIELDS: dict[str, tuple[str, ...]] = {
    REPEAT: ("question",),
    "topic_watch": ("topic",),
    "dates_ahead": ("days",),
}
_MEANINGS = {
    "weekly_changes": "a digest of what is new or changed in the sources",
    "topic_watch": "tell when a document about a topic appears or changes",
    "dates_ahead": "remind of expiry, end, or review dates of documents",
    "source_problems": "tell when a connected source stops working",
    REPEAT: "ask the same question again at a regular time",
}
_SYSTEM = (
    "You turn one sentence into settings for a regular task. Reply with JSON only. Keys: "
    '"recipe" (one of the listed names, or "none" when the sentence is a normal question or '
    'does not ask for something regular), "question" (the full question to repeat, without the '
    'time), "topic" (a few words), "days" (how many days before a date, a number), "place" (the '
    'name of a source or collection, only if the sentence names one), "name" (a title of at most '
    'six words in the language of the sentence), "schedule" with "kind" (daily, weekdays, '
    'weekly, monthly, monthly_first, on_change), "time" (HH:MM), "weekday" (monday to sunday), '
    '"day" (1 to 28), "at_most" (hourly, daily, weekly). Leave out what the sentence does not say.'
)

logger = get_logger("automations.drafting")
_collections = CollectionRepository()


def short_name(text: str) -> str:
    clean = " ".join(text.split())
    if len(clean) <= _NAME_CHARS:
        return clean
    return clean[: _NAME_CHARS + 1].rsplit(" ", 1)[0][:_NAME_CHARS] + "..."


def repeat_draft(text: str, *, timezone: str) -> Draft:
    recipe = get_recipe(REPEAT)
    assert recipe is not None
    return Draft(
        recipe_key=REPEAT,
        name=short_name(text),
        settings=recipe.settings_model.model_validate(
            {"question": text, "scope": {"mode": "all"}}
        ).model_dump(mode="json"),
        schedule=recipe.default_schedule.model_copy(update={"timezone": timezone}),
    )


def _available(caller: Caller) -> list[Recipe]:
    return [
        recipe
        for recipe in all_recipes()
        if not is_disabled(recipe.key)
        and any(recipe.allows(role) for role in caller.principal.roles)
    ]


async def _ask_model(
    session: AsyncSession, caller: Caller, text: str, recipes: list[Recipe], now: datetime
) -> dict[str, Any] | None:
    """One small call, counted in usage and budget; ``None`` when it is not possible."""
    organization_id = caller.organization_id
    quota = await check_quota(session, organization_id=organization_id, quota_type=QuotaType.tokens)
    row = await lock_organization(session, organization_id=organization_id)
    if not quota.allowed or used_in(row, now) >= budget_of(row):
        await session.commit()
        return None
    profile = await utility_profile(session, organization_id)
    await session.commit()  # nothing is held while the model answers
    boundary = new_context_boundary()
    listed = "\n".join(f"- {r.key}: {_MEANINGS.get(r.key, r.key)}" for r in recipes)
    try:
        reply = await call_utility(
            profile=profile,
            system=_SYSTEM,
            prompt=f"Tasks:\n{listed}\n\nSentence:\n"
            + wrap_context(neutralise_markers(text), boundary),
            boundary=boundary,
            task="automation_draft",
            max_tokens=300,
        )
    except Exception as exc:
        logger.warning(
            "automations.draft.failed",
            organization_id=str(organization_id),
            error_type=type(exc).__name__,
        )
        return None
    row = await lock_organization(session, organization_id=organization_id)
    charge(row, spent=float(reply.usage.cost_usd or 0), now=now)
    await record_utility_usage(
        session,
        organization_id=organization_id,
        user_id=caller.user_id,
        usage=reply.usage,
        metadata={"stage": "draft"},
    )
    await session.commit()
    return reply.data


async def _find_place(session: AsyncSession, caller: Caller, name: str) -> dict[str, Any] | None:
    """The collection or connection with this name that the person may see."""
    wanted = " ".join(name.casefold().split())
    collections = await _collections.list(
        session,
        organization_id=caller.organization_id,
        user_id=caller.user_id,
        user_roles=list(caller.principal.roles),
        name_query=name[:100],
        limit=_MAX_PLACES,
    )
    connections = await session.execute(
        select(ConnectorConnection.id, ConnectorConnection.display_name)
        .where(
            ConnectorConnection.organization_id == caller.organization_id,
            ConnectorConnection.status == ConnectorConnectionStatus.active.value,
        )
        .limit(_MAX_PLACES)
    )
    named: list[tuple[str, dict[str, Any]]] = [
        (row.name, {"mode": "collections", "collection_ids": [str(row.id)]}) for row in collections
    ]
    named += [
        (row[1], {"mode": "connections", "connection_ids": [str(row[0])]})
        for row in connections.all()
    ]
    exact = [place for known, place in named if known.casefold() == wanted]
    close = [place for known, place in named if wanted in known.casefold()]
    found = exact or close
    # Two places fit: the person chooses.
    return found[0] if len(found) == 1 else None


def _schedule(recipe: Recipe, value: Any, timezone: str) -> tuple[Schedule, bool]:
    """What the sentence said on top of the recipe's normal time; ``False`` if it cannot be."""
    default = recipe.default_schedule.model_copy(update={"timezone": timezone})
    said = {k: v for k, v in (value if isinstance(value, dict) else {}).items() if v is not None}
    said = {key: said[key] for key in _SCHEDULE_FIELDS if key in said}
    if not said:
        return default, True
    try:
        schedule = Schedule.model_validate(default.model_dump() | said)
    except ValidationError:
        return default, False
    return (schedule, True) if schedule.kind in recipe.schedules else (default, False)


async def _fill(
    session: AsyncSession, caller: Caller, text: str, timezone: str, reply: dict[str, Any]
) -> DraftResponse | None:
    """``None`` when the reply does not name a task this person can use."""
    recipe = next((r for r in _available(caller) if r.key == reply.get("recipe")), None)
    if recipe is None:
        return None
    notes: list[str] = []
    chosen: dict[str, Any] = {"scope": {"mode": "all"}}
    place = reply.get("place")
    if isinstance(place, str) and place.strip():
        found = await _find_place(session, caller, place.strip())
        if found is not None:
            chosen["scope"] = found
        else:
            notes.append("place_not_found")
    for field in _FIELDS.get(recipe.key, ()):
        if reply.get(field) is not None:
            chosen[field] = reply[field]
    if recipe.key == REPEAT:
        chosen.setdefault("question", text)
    try:
        filled = recipe.settings_model.model_validate(chosen)
    except ValidationError:
        return None
    schedule, understood = _schedule(recipe, reply.get("schedule"), timezone)
    if not understood:
        notes.append("time_not_understood")
    name = reply.get("name")
    return DraftResponse(
        matched=True,
        draft=Draft(
            recipe_key=recipe.key,
            name=short_name(name if isinstance(name, str) and name.strip() else text),
            settings=filled.model_dump(mode="json"),
            schedule=schedule,
        ),
        notes=notes,
    )


async def draft(
    session: AsyncSession, caller: Caller, payload: DraftRequest, *, now: datetime
) -> DraftResponse:
    await check_switch(session, caller)
    text = " ".join(payload.text.split())
    timezone = payload.timezone
    if payload.repeat_question:
        return DraftResponse(matched=True, draft=repeat_draft(text, timezone=timezone))
    if not asks_for_automation(text):
        return DraftResponse(matched=False)
    recipes = _available(caller)
    reply = await _ask_model(session, caller, text, recipes, now)
    if reply is not None and reply.get("recipe") == "none":
        return DraftResponse(matched=False)
    filled = await _fill(session, caller, text, timezone, reply) if reply is not None else None
    if filled is not None:
        return filled
    # The words fit but the details are missing: offer to repeat the sentence as a question.
    return DraftResponse(
        matched=True, draft=repeat_draft(text, timezone=timezone), notes=["not_understood"]
    )
