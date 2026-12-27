"""A2: what is new or changed in the sources, with a short summary on top (AU-07).

The list comes from the database. Only the summary uses a model, over passages of the listed
documents. When it fails or the budget is used up, the list is shown without it.
"""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import func, select

from app.core.config import settings
from app.core.logging import get_logger
from app.domains.automations.errors import CostLimit, LeaseLost, RunStopped
from app.domains.automations.recipes.base import (
    Outcome,
    Part,
    Passage,
    Recipe,
    RecipeSettings,
    RunContext,
    SourceRef,
)
from app.domains.automations.recipes.parts import answer_part, figure_part, notice_part
from app.domains.automations.schemas.choices import Schedule
from app.domains.automations.services.change_list import Change, list_changes
from app.domains.automations.services.places import source_names
from app.models.automation_result import AutomationPartType
from app.models.document import DocumentChunk

VERSION = 1
_MAX_PASSAGE_CHARS = 1500
# English like every prompt of the app; the answer language is a setting of its own.
_INSTRUCTION = (
    "In at most three short sentences, what do these new and changed documents say that is "
    "most important to know, according to the passages?"
)

logger = get_logger("automations.weekly_changes")


async def opening_passages(ctx: RunContext, changes: list[Change]) -> list[Passage]:
    """The first passage of each document, in the order of the changes."""
    titles = {change.facts.document_id: change.facts.title for change in changes}
    first = (
        select(DocumentChunk.document_id, func.min(DocumentChunk.chunk_index).label("position"))
        .where(
            DocumentChunk.organization_id == ctx.organization_id,
            DocumentChunk.document_id.in_(titles),
        )
        .group_by(DocumentChunk.document_id)
        .subquery()
    )
    async with ctx.sessions() as session:
        rows = await session.execute(
            select(
                DocumentChunk.document_id,
                DocumentChunk.id,
                DocumentChunk.text,
                DocumentChunk.page_number,
            ).join(
                first,
                (first.c.document_id == DocumentChunk.document_id)
                & (first.c.position == DocumentChunk.chunk_index),
            )
        )
        found: dict[UUID, Passage] = {}
        for document_id, chunk_id, text, page in rows.all():
            found.setdefault(
                document_id,
                Passage(
                    document_id, chunk_id, titles[document_id], text[:_MAX_PASSAGE_CHARS], page
                ),
            )
    return [found[document_id] for document_id in titles if document_id in found]


async def _summary(ctx: RunContext, changes: list[Change]) -> Part | None:
    # A changed text usually matters more than a new file, a new file more than new access.
    order = {"changed": 0, "new": 1, "gained": 2}
    ranked = sorted(changes, key=lambda change: order[change.kind])
    passages = await opening_passages(ctx, ranked[: settings.automation_summary_max_passages])
    if not passages:
        return None
    try:
        answer = await ctx.tools.ask(_INSTRUCTION, scope=ctx.settings.scope, passages=passages)
    except LeaseLost:
        raise
    except (CostLimit, RunStopped):
        return notice_part("summary_no_budget")
    except Exception as exc:
        logger.warning(
            "automations.summary.failed",
            automation_id=str(ctx.automation_id),
            error_type=type(exc).__name__,
        )
        return notice_part("summary_failed")
    return answer_part(answer, role="summary") if answer.found else None


async def run(ctx: RunContext) -> Outcome:
    changes = await list_changes(ctx, ctx.settings.scope)
    counts = {kind: 0 for kind in ("new", "changed", "gained")}
    for change in changes.items:
        counts[change.kind] += 1
    if changes.removed:
        counts["removed"] = changes.removed
    news = bool(changes.items or changes.removed)
    parts: list[Part] = []
    shown = list(changes.items[: settings.automation_max_list_items])
    if shown:
        summary = await _summary(ctx, shown)
        if summary is not None:
            parts.append(summary)
        names = await source_names(
            ctx.sessions,
            organization_id=ctx.organization_id,
            item_ids=[c.facts.item_id for c in shown if c.facts.item_id is not None],
        )
        parts.extend(
            Part(
                type=AutomationPartType.list,
                content={
                    "group": change.kind,
                    "document_id": str(change.facts.document_id),
                    "title": change.facts.title,
                    # ``None``: uploaded by a person.
                    "source": names.get(change.facts.item_id) if change.facts.item_id else None,
                    "at": change.at.isoformat(),
                },
                sources=(SourceRef(change.facts.document_id),),
            )
            for change in shown
        )
    if len(changes.items) > len(shown):
        parts.append(figure_part("more", len(changes.items) - len(shown)))
    if changes.removed:
        parts.append(figure_part("removed", changes.removed))
    if news and changes.removed is None:
        parts.append(notice_part("removed_not_counted"))
    return Outcome(
        news=news,
        parts=tuple(parts),
        counts=counts,
        documents_checked=changes.checked,
        documents_changed=len(changes.items),
        memory={"told": changes.told} if changes.seen is None else {},
        seen=changes.seen,
    )


WEEKLY_CHANGES = Recipe(
    key="weekly_changes",
    version=VERSION,
    settings_model=RecipeSettings,
    schedules=("daily", "weekdays", "weekly", "monthly", "monthly_first", "manual"),
    default_schedule=Schedule(kind="weekly", weekday="monday"),
    run=run,
)
