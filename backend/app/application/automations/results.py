"""What a person sees of a result (AU-05, plan 7.3).

A part is shown only while the reader may read every document the model was given for it. The
check runs on every read, at delivery, and for a follow-up, and it is the one of the chat
pipeline (``services/reading.py``). Hidden parts leave one neutral marker: no titles, no count.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.models import AuthenticatedPrincipal
from app.domains.automations.errors import AutomationError
from app.domains.automations.recipes.registry import get_recipe
from app.domains.automations.repositories import results as repository
from app.domains.automations.services.reading import readable_documents
from app.models.automation import Automation
from app.models.automation_result import (
    AutomationResult,
    AutomationResultRead,
)


@dataclass(frozen=True)
class Visible:
    parts: tuple[dict[str, Any], ...]
    hidden: bool


def _allows(automation: Automation, principal: AuthenticatedPrincipal) -> bool:
    """A result of an admin recipe is for admins, also after a role was taken away."""
    recipe = get_recipe(automation.recipe_key)
    return recipe is None or any(recipe.allows(role) for role in principal.roles)


async def visible_parts(
    session: AsyncSession,
    *,
    principal: AuthenticatedPrincipal,
    result: AutomationResult,
    automation: Automation,
) -> Visible:
    parts = await repository.parts_with_sources(
        session, organization_id=result.organization_id, result_id=result.id
    )
    if not _allows(automation, principal):
        return Visible((), hidden=bool(parts))
    readable = await readable_documents(
        session,
        principal=principal,
        organization_id=result.organization_id,
        document_ids=(document_id for _, sources in parts for document_id in sources),
    )
    shown = tuple(
        {"type": part.type, "content": part.content}
        for part, sources in parts
        # Fewer rows than were written: a document row is gone, so nobody can check it.
        if len(sources) >= part.source_count and all(d in readable for d in sources)
    )
    return Visible(shown, hidden=len(shown) < len(parts))


async def load(
    session: AsyncSession, *, organization_id: UUID, user_id: UUID, result_id: UUID
) -> tuple[AutomationResult, Automation]:
    row = await repository.get_own(
        session, organization_id=organization_id, user_id=user_id, result_id=result_id
    )
    if row is None:
        raise AutomationError("result_not_found", "Result not found", status_code=404)
    return row


async def mark_read(
    session: AsyncSession,
    *,
    organization_id: UUID,
    user_id: UUID,
    result_id: UUID,
    now: datetime,
    rating: str | None = None,
) -> AutomationResultRead:
    """Opened, and with ``rating`` also rated. Repeating it changes nothing."""
    result, _ = await load(
        session, organization_id=organization_id, user_id=user_id, result_id=result_id
    )
    row = (await repository.reads(session, user_id=user_id, result_ids=[result.id])).get(result.id)
    if row is None:
        row = AutomationResultRead(
            organization_id=organization_id, result_id=result.id, user_id=user_id, opened_at=now
        )
        session.add(row)
    if rating is not None:
        row.rating = rating
    await session.flush()
    return row
