"""Import apply: round trip with the real exporter into a second database (R17-07, R17-08)."""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.portability import import_apply as ia
from app.core.config import settings
from app.models.organization import Organization
from tests.portability_apply_support import (
    ApplyStore,
    apply_env,
    export_world,
    job_row,
    new_operator,
    validated_job,
)
from tests.portability_archive_support import PASSPHRASE
from tests.portability_export_support import World, seed_world
from tests.portability_import_support import target_db


@pytest.fixture(autouse=True)
def _small_parts(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "portability_upload_min_part_bytes", 1)


@pytest.fixture
async def world(db_session: AsyncSession) -> World:
    return await seed_world(db_session)


@pytest.fixture
async def target(sqlite_template_db: Path, tmp_path: Path) -> AsyncIterator[AsyncSession]:
    async for session in target_db(sqlite_template_db, tmp_path):
        yield session


async def count(session: AsyncSession, table: Any, **where: Any) -> int:
    stmt = select(func.count()).select_from(table)
    for key, value in where.items():
        stmt = stmt.where(table.c[key] == value)
    return int((await session.execute(stmt)).scalar_one())


async def test_round_trip_smoke(
    db_session: AsyncSession, world: World, target: AsyncSession
) -> None:
    data = await export_world(db_session, world)
    store = ApplyStore()
    operator = await new_operator(target)
    job_id = await validated_job(target, store, data, operator)
    env = apply_env(target, store)
    outcome = await ia.run_apply_job(
        organization_id=operator, job_id=job_id, passphrase=PASSPHRASE, env=env
    )
    job = await job_row(target, job_id)
    assert outcome == "completed", job.error_message
    org = await target.get(Organization, job.target_organization_id)
    assert org is not None and org.lifecycle_state == "active"
    assert isinstance(org.id, UUID)
