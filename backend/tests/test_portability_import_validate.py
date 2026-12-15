"""Import validation and dry run over real exports (R17-06)."""

from __future__ import annotations

import io
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.portability.services.import_.validator import validate_archive
from tests.portability_archive_support import PASSPHRASE
from tests.portability_export_support import World, seed_world
from tests.portability_import_support import export_org, make_validation_deps, target_db


@pytest.fixture
async def world(db_session: AsyncSession) -> World:
    return await seed_world(db_session)


@pytest.fixture
async def target(sqlite_template_db: Path, tmp_path: Path) -> AsyncIterator[AsyncSession]:
    async for session in target_db(sqlite_template_db, tmp_path):
        yield session


async def test_valid_archive_validates_and_plans(
    db_session: AsyncSession, world: World, target: AsyncSession
) -> None:
    data = await export_org(db_session, world)
    stages: list[str] = []
    deps = make_validation_deps(target, stages=stages)
    report = await validate_archive(io.BytesIO(data), PASSPHRASE, deps)
    assert report.errors == [], report.errors
    assert report.ok and report.plan is not None
    plan = report.plan
    assert stages == ["verifying", "validating"]
    assert plan.id_mode == "preserve" and plan.id_collisions == {}
    by_table = {t.table: t for t in plan.tables}
    assert by_table["documents"].to_create == 3
    assert plan.identity.users_in_archive == 2 and plan.identity.to_create == 2
    print(report.model_dump_json(indent=1, exclude={"plan": {"tables"}}))
