"""Every golden archive of ``tests/fixtures/archives`` imports with the current code (R17-11)."""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.portability import import_apply as ia
from app.db.base import Base
from tests.portability_apply_scenario import Scenario
from tests.portability_apply_support import new_operator, validated_job
from tests.portability_golden import GOLDEN_DIR, GOLDEN_PASSPHRASE, ensure_reference_rows
from tests.portability_roundtrip_support import dump_archive

pytest_plugins = ["tests.portability_apply_scenario"]
ARCHIVES = sorted(GOLDEN_DIR.glob("*.rxa"))
T = Base.metadata.tables


def test_golden_folder_is_populated_and_small() -> None:
    assert ARCHIVES
    assert all(path.stat().st_size < 200_000 for path in ARCHIVES)


@pytest.mark.parametrize("path", ARCHIVES, ids=lambda p: p.stem)
async def test_golden_archive_validates_and_applies(
    path: Path, db_session: AsyncSession, target: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    data = path.read_bytes()
    dump = dump_archive(data, GOLDEN_PASSPHRASE)
    assert dump.manifest.format_version == "2.0"
    await ensure_reference_rows(target, dump)
    sc = Scenario(db_session, None, target)  # type: ignore[arg-type]
    sc.operator = await new_operator(target)
    sc.job_id = await validated_job(
        target, sc.store, data, sc.operator, passphrase=GOLDEN_PASSPHRASE
    )
    sc.outcome = await ia.run_apply_job(
        organization_id=sc.operator,
        job_id=sc.job_id,
        passphrase=GOLDEN_PASSPHRASE,
        env=sc.env(),
    )
    job = await sc.job()
    assert sc.outcome == "completed", (job.error_message, job.validation_errors_json)
    org = await sc.org()
    for table in ("documents", "chat_messages", "organization_members"):
        assert dump.tables[table]
        assert (
            await sc.count(table, **({"organization_id": org} if table != "chat_messages" else {}))
            >= 1
        )
