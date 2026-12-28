"""Persistence of content detectors (R19-05)."""

from __future__ import annotations

from collections.abc import Collection
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import case, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.ai_content import ContentDetector, ContentDetectorKind

BUILTIN_NAME = "Personal data patterns"
_BUILTIN = ContentDetector.kind == ContentDetectorKind.builtin_pii.value


class ContentDetectorRepository:
    async def list_all(
        self, session: AsyncSession, *, organization_id: UUID, limit: int
    ) -> list[ContentDetector]:
        stmt = (
            select(ContentDetector)
            .where(ContentDetector.organization_id == organization_id)
            .order_by(case((_BUILTIN, 0), else_=1), ContentDetector.name, ContentDetector.id)
            .limit(limit)
        )
        return list((await session.execute(stmt)).scalars().all())

    async def enabled(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        limit: int,
        ids: Collection[UUID] | None = None,
        kind: ContentDetectorKind | None = None,
        blocks_answers: bool | None = None,
    ) -> list[ContentDetector]:
        stmt = (
            select(ContentDetector)
            .where(
                ContentDetector.organization_id == organization_id,
                ContentDetector.enabled.is_(True),
            )
            .order_by(ContentDetector.id)
            .limit(limit)
        )
        if ids is not None:
            stmt = stmt.where(ContentDetector.id.in_(ids))
        if kind is not None:
            stmt = stmt.where(ContentDetector.kind == kind.value)
        if blocks_answers is not None:
            stmt = stmt.where(ContentDetector.blocks_answers.is_(blocks_answers))
        return list((await session.execute(stmt)).scalars().all())

    async def get(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        detector_id: UUID,
        lock: bool = False,
    ) -> ContentDetector | None:
        stmt = select(ContentDetector).where(
            ContentDetector.organization_id == organization_id, ContentDetector.id == detector_id
        )
        if lock:
            stmt = stmt.with_for_update().execution_options(populate_existing=True)
        return (await session.execute(stmt)).scalar_one_or_none()

    async def count(self, session: AsyncSession, *, organization_id: UUID) -> int:
        stmt = select(func.count(ContentDetector.id)).where(
            ContentDetector.organization_id == organization_id
        )
        return int(await session.scalar(stmt) or 0)

    async def ensure_builtin(self, session: AsyncSession, *, organization_id: UUID) -> None:
        """The organization's built-in detector row; an existing one is kept."""
        postgres = session.get_bind().dialect.name == "postgresql"
        insert: Any = pg_insert if postgres else sqlite_insert
        await session.execute(
            insert(ContentDetector)
            .values(
                id=uuid4(),
                organization_id=organization_id,
                kind=ContentDetectorKind.builtin_pii.value,
                name=BUILTIN_NAME,
                config={},
                enabled=True,
                version=1,
                blocks_answers=False,
            )
            .on_conflict_do_nothing()
        )
