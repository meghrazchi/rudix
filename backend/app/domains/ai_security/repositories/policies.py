"""Persistence of detection policies (R19-03)."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.ai_security.detectors.base import Detector
from app.models.ai_security import AiSecurityPolicy

_BUILTIN = AiSecurityPolicy.is_builtin


class PolicyRepository:
    async def list_all(
        self, session: AsyncSession, *, organization_id: UUID, limit: int
    ) -> list[AiSecurityPolicy]:
        stmt = (
            select(AiSecurityPolicy)
            .where(AiSecurityPolicy.organization_id == organization_id)
            .order_by(_BUILTIN.desc(), AiSecurityPolicy.name, AiSecurityPolicy.id)
            .limit(limit)
        )
        return list((await session.execute(stmt)).scalars().all())

    async def get_for_update(
        self, session: AsyncSession, *, organization_id: UUID, policy_id: UUID
    ) -> AiSecurityPolicy | None:
        stmt = (
            select(AiSecurityPolicy)
            .where(
                AiSecurityPolicy.organization_id == organization_id,
                AiSecurityPolicy.id == policy_id,
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return (await session.execute(stmt)).scalar_one_or_none()

    async def count(self, session: AsyncSession, *, organization_id: UUID) -> int:
        stmt = select(func.count(AiSecurityPolicy.id)).where(
            AiSecurityPolicy.organization_id == organization_id
        )
        return int(await session.scalar(stmt) or 0)

    async def ensure_builtin(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        detectors: Sequence[Detector[Any]],
    ) -> None:
        """Seed the built-in policies, enabled in ``record`` mode; existing ones are kept."""
        postgres = session.get_bind().dialect.name == "postgresql"
        insert: Any = pg_insert if postgres else sqlite_insert
        await session.execute(
            insert(AiSecurityPolicy)
            .values(
                [
                    {
                        "id": uuid4(),
                        "organization_id": organization_id,
                        "name": detector.default_name,
                        "detector": detector.key.value,
                        "is_builtin": True,
                        "enabled": True,
                        "severity": detector.default_severity.value,
                        "thresholds": {},
                        "applies_to": "all",
                        "agent_ids": [],
                        "action": "record",
                        "version": 1,
                    }
                    for detector in detectors
                ]
            )
            .on_conflict_do_nothing()
        )
