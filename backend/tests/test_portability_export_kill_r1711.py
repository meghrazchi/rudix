"""Export killed between stages: nothing published, org released, a new export succeeds."""

from __future__ import annotations

from typing import Any
from uuid import UUID

import pytest
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.application.portability import export_job as ej
from app.domains.portability.services import org_lifecycle
from app.domains.portability.services.export.options import ExportOptions
from app.domains.portability.services.export.progress import ProgressTracker
from app.models.portability import WorkspacePortabilityJob
from tests.portability_apply_crash import Crash
from tests.portability_archive_support import PASSPHRASE
from tests.portability_export_support import (
    FakeNeo4j,
    FakeQdrant,
    FakeS3,
    World,
    make_deps,
    seed_world,
)


@pytest.fixture(autouse=True)
def _maintenance(db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ej, "_maintenance", lambda: _factory(db_session)())


def _factory(session: AsyncSession) -> Any:
    return async_sessionmaker(bind=session.bind, class_=AsyncSession, expire_on_commit=False)


async def _job(session: AsyncSession, world: World) -> UUID:
    job = await ej.create_export_job(
        session,
        organization_id=world.org_a,
        user_id=world.user_a,
        options=ExportOptions(freeze=True),
    )
    await session.commit()
    return job.id


async def _run(session: AsyncSession, world: World, job_id: UUID, storage: FakeS3) -> str:
    points = [("p", [0.1], {"organization_id": str(world.org_a)})]
    graph = FakeNeo4j([{"id": "n", "labels": ["A"], "properties": {}}], [])
    return await ej.run_export_job(
        organization_id=world.org_a,
        job_id=job_id,
        passphrase=PASSPHRASE,
        session_factory=_factory(session),
        deps_factory=lambda _o: make_deps(session, storage, FakeQdrant(points), graph),
    )


@pytest.mark.parametrize("stage", ["tables", "objects", "vectors", "graph", "finalize"])
async def test_kill_in_every_export_stage_publishes_nothing_and_a_new_export_works(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch, stage: str
) -> None:
    world = await seed_world(db_session)
    storage = FakeS3(world.storage)
    job_id = await _job(db_session, world)
    original = ProgressTracker.stage

    async def dying(self: ProgressTracker, name: str, **extra: Any) -> None:
        if name == stage:
            raise Crash
        await original(self, name, **extra)

    with monkeypatch.context() as patch:
        patch.setattr(ProgressTracker, "stage", dying)
        with pytest.raises(Crash):
            await _run(db_session, world, job_id, storage)
    assert storage.uploads == {}
    db_session.expire_all()
    assert await org_lifecycle.get_state(db_session, world.org_a) == org_lifecycle.State.active
    # The dead job is marked failed (retention does this for stale jobs), a new export runs.
    await db_session.execute(
        update(WorkspacePortabilityJob)
        .where(WorkspacePortabilityJob.id == job_id)
        .values(status="failed", stage="failed")
    )
    await db_session.commit()
    second = await _job(db_session, world)
    assert await _run(db_session, world, second, storage) == "completed"
    assert len(storage.uploads) == 1
    row = (
        await db_session.execute(
            select(WorkspacePortabilityJob).where(WorkspacePortabilityJob.id == second)
        )
    ).scalar_one()
    assert row.status == "completed"
