"""The switches that stop automations; read again at every step (plan, 7.8)."""

from __future__ import annotations

from typing import Literal
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.domains.admin.services.feature_flag_service import FeatureFlagService
from app.domains.automations.recipes.registry import is_disabled
from app.models.automation import AutomationOrgSettings

FLAG_NAME = "automations"
_flags = FeatureFlagService()


Stop = Literal["paused_by_operator", "feature_disabled", "disabled_by_admin"]


async def organization_switch(session: AsyncSession, *, organization_id: UUID) -> Stop | None:
    """Why nothing runs for this organization, or ``None``."""
    if settings.automations_paused:
        return "paused_by_operator"
    if not await _flags.is_enabled(session, organization_id=organization_id, flag_name=FLAG_NAME):
        return "feature_disabled"
    enabled = (
        await session.execute(
            select(AutomationOrgSettings.enabled).where(
                AutomationOrgSettings.organization_id == organization_id
            )
        )
    ).scalar_one_or_none()
    return "disabled_by_admin" if enabled is False else None


async def stopped_by(
    session: AsyncSession, *, organization_id: UUID, recipe_key: str
) -> str | None:
    if is_disabled(recipe_key):
        return "recipe_disabled"
    return await organization_switch(session, organization_id=organization_id)
