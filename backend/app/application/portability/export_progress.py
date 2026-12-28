"""Persists export progress on the job row and reports cancellation (R17-04)."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.tenant_context import bind_session_tenant
from app.models.portability import WorkspacePortabilityJob

JobSessionFactory = Callable[[], AsyncSession]


class JobProgressSink:
    """Each call uses its own short transaction, so progress is visible while the export runs."""

    def __init__(self, factory: JobSessionFactory, organization_id: UUID, job_id: UUID) -> None:
        self._factory = factory
        self._org = organization_id
        self._job = job_id

    def _session(self) -> AsyncSession:
        session = self._factory()
        bind_session_tenant(session, self._org)
        return session

    async def publish(self, stage: str, progress: dict[str, Any]) -> None:
        async with self._session() as session:
            await session.execute(
                update(WorkspacePortabilityJob)
                .where(
                    WorkspacePortabilityJob.id == self._job,
                    WorkspacePortabilityJob.organization_id == self._org,
                )
                .values(
                    stage=stage,
                    progress_json=progress,
                    checkpoint_json={"stage": stage, "tables_done": progress.get("tables_done")},
                    records_processed=int(progress.get("rows", 0)),
                    updated_at=datetime.now(UTC),
                )
            )
            await session.commit()

    async def cancel_requested(self) -> bool:
        async with self._session() as session:
            value = (
                await session.execute(
                    select(WorkspacePortabilityJob.cancel_requested_at).where(
                        WorkspacePortabilityJob.id == self._job,
                        WorkspacePortabilityJob.organization_id == self._org,
                    )
                )
            ).scalar_one_or_none()
        return value is not None
