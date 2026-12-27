"""A4: expiry, review, and organization dates that come up (AU-06). No model.

Dates are read from document fields, never guessed from the text. How many documents have no
date is part of every result, so an empty list is not read as "nothing expires".
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from typing import Literal
from uuid import UUID

from pydantic import Field
from sqlalchemy import select

from app.core.config import settings
from app.domains.automations.recipes.base import (
    Outcome,
    Part,
    Recipe,
    RecipeSettings,
    RunContext,
    SourceRef,
)
from app.domains.automations.recipes.parts import figure_part
from app.domains.automations.schemas.choices import Schedule
from app.domains.automations.services.places import Facts, read_place, resolve_place
from app.models.automation_result import AutomationPartType
from app.models.metadata import DocumentMetadata, MetadataField
from app.models.user import User
from app.shared.scheduling import zone

VERSION = 1
DateKind = Literal["expiry", "review", "field"]
# A date that has just passed is still worth telling once.
_PAST = 7
# A date inside this many days is told a second time.
_SOON = 7
_BATCH = 500
_MAX_REMEMBERED = 2000


def _all_kinds() -> list[DateKind]:
    return ["expiry", "review", "field"]


class DatesSettings(RecipeSettings):
    dates: list[DateKind] = Field(default_factory=_all_kinds, min_length=1, max_length=3)
    days: int = Field(default=30, ge=1, le=365)


@dataclass(frozen=True)
class DatedRow:
    facts: Facts
    kind: str
    # Name of an organization date field; ``None`` for the fixed kinds.
    label: str | None
    on: date

    @property
    def key(self) -> str:
        return f"{self.facts.document_id}:{self.kind}:{self.label or ''}:{self.on.isoformat()}"


def _fixed_dates(facts: Facts, kinds: list[DateKind]) -> list[DatedRow]:
    rows = []
    if "expiry" in kinds and facts.expiry_date:
        rows.append(DatedRow(facts, "expiry", None, facts.expiry_date))
    if "review" in kinds:
        for on in sorted({d for d in (facts.review_date, facts.review_due_date) if d}):
            rows.append(DatedRow(facts, "review", None, on))
    return rows


def _parse(value: str | None) -> date | None:
    try:
        return date.fromisoformat((value or "").strip()[:10])
    except ValueError:
        return None


async def _field_dates(ctx: RunContext, found: dict[UUID, Facts]) -> list[DatedRow]:
    """Values of the organization's own date fields (metadata)."""
    rows: list[DatedRow] = []
    ids = list(found)
    for start in range(0, len(ids), _BATCH):
        async with ctx.sessions() as session:
            values = await session.execute(
                select(
                    DocumentMetadata.document_id,
                    MetadataField.display_name,
                    DocumentMetadata.value_text,
                )
                .join(MetadataField, MetadataField.id == DocumentMetadata.field_id)
                .where(
                    DocumentMetadata.organization_id == ctx.organization_id,
                    DocumentMetadata.document_id.in_(ids[start : start + _BATCH]),
                    MetadataField.field_type == "date",
                    MetadataField.is_active.is_(True),
                )
            )
            for document_id, label, text in values.all():
                on = _parse(text)
                if on is not None:
                    rows.append(DatedRow(found[document_id], "field", label, on))
    return rows


async def _owner_names(ctx: RunContext, rows: list[DatedRow]) -> dict[UUID, str]:
    ids = {row.facts.review_owner_id for row in rows if row.facts.review_owner_id}
    if not ids:
        return {}
    async with ctx.sessions() as session:
        users = await session.execute(
            select(User.id, User.display_name, User.email).where(User.id.in_(ids))
        )
        return {row[0]: row[1] or row[2] for row in users.all()}


async def run(ctx: RunContext) -> Outcome:
    chosen: DatesSettings = ctx.settings
    today = ctx.now.astimezone(zone(ctx.timezone)).date()
    ids = await resolve_place(
        ctx.sessions,
        principal=ctx.principal,
        organization_id=ctx.organization_id,
        place=chosen.scope,
    )
    found = await read_place(
        ctx.sessions,
        principal=ctx.principal,
        organization_id=ctx.organization_id,
        place=chosen.scope,
        document_ids=ids,
    )
    dated = [row for facts in found.values() for row in _fixed_dates(facts, chosen.dates)]
    if "field" in chosen.dates:
        dated += await _field_dates(ctx, found)
    without = len(found) - len({row.facts.document_id for row in dated})
    first, last = today - timedelta(days=_PAST), today + timedelta(days=chosen.days)
    rows = sorted(
        (row for row in dated if first <= row.on <= last), key=lambda row: (row.on, row.key)
    )
    before = dict(ctx.memory.get("told") or {})
    told = {row.key: "soon" if row.on <= today + timedelta(days=_SOON) else "later" for row in rows}
    fresh = {key for key, bucket in told.items() if before.get(key) not in (bucket, "soon")}
    shown = rows[: settings.automation_max_list_items]
    names = await _owner_names(ctx, shown)
    parts = [
        Part(
            type=AutomationPartType.table,
            content={
                "group": "dates",
                "document_id": str(row.facts.document_id),
                "title": row.facts.title,
                "kind": row.kind,
                "label": row.label,
                "date": row.on.isoformat(),
                "days_left": (row.on - today).days,
                "owner": names.get(row.facts.review_owner_id)
                if row.facts.review_owner_id
                else None,
                "is_new": row.key in fresh,
            },
            sources=(SourceRef(row.facts.document_id),),
        )
        for row in shown
    ]
    if len(rows) > len(shown):
        parts.append(figure_part("more", len(rows) - len(shown)))
    parts.append(figure_part("without_date", without))
    return Outcome(
        news=bool(fresh),
        parts=tuple(parts),
        counts={"dates": len(rows), "new": len(fresh), "without_date": without},
        documents_checked=len(found),
        documents_changed=len(fresh),
        memory={"told": dict(list(told.items())[:_MAX_REMEMBERED])},
    )


DATES_AHEAD = Recipe(
    key="dates_ahead",
    version=VERSION,
    settings_model=DatesSettings,
    schedules=("daily", "weekdays", "weekly", "monthly", "monthly_first", "manual"),
    default_schedule=Schedule(kind="weekly", weekday="monday"),
    run=run,
    uses_model=False,
    catch_up=True,
)
