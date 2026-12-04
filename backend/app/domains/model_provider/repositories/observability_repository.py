"""Persistence of an organization's own Langfuse project (1.1.0, R11-10)."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.observability_settings import OrgObservabilitySettings


class ObservabilitySettingsRepository:
    async def get(
        self, session: AsyncSession, *, organization_id: UUID
    ) -> OrgObservabilitySettings | None:
        result = await session.execute(
            select(OrgObservabilitySettings).where(
                OrgObservabilitySettings.organization_id == organization_id
            )
        )
        return result.scalar_one_or_none()

    async def save(self, session: AsyncSession, row: OrgObservabilitySettings) -> None:
        session.add(row)
        await session.flush()

    async def delete(self, session: AsyncSession, row: OrgObservabilitySettings) -> None:
        await session.delete(row)
        await session.flush()
