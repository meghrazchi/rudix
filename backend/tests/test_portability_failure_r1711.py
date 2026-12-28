"""Kill, resume, cancel and rollback at every stage over a full generic organization (R17-11)."""

from __future__ import annotations

from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.portability import import_apply as ia
from app.application.portability import import_validate as iv
from app.core.config import settings
from app.db.base import Base
from app.domains.portability.services.apply.progress import Control
from tests.portability_apply_crash import Crash, fail_on_call
from tests.portability_apply_scenario import Scenario
from tests.portability_apply_support import FakeGraph, new_operator, validated_job
from tests.portability_export_support import FakeNeo4j
from tests.portability_generic_seed import Seeded, copy_reference, seed_organization
from tests.portability_roundtrip_support import attach_files, export_archive

pytest_plugins = ["tests.portability_apply_scenario"]
T = Base.metadata.tables


async def _scenario(
    source: AsyncSession, target: AsyncSession, *, with_validation: bool = True
) -> tuple[Scenario, Seeded, bytes]:
    org = uuid4()
    seeded = await seed_organization(source, org, tag=f"f{uuid4().hex[:6]}")
    await attach_files(source, seeded)
    chunk = seeded.first("document_chunks")
    document = seeded.first("documents")
    points = [
        (
            "p1",
            [0.1, 0.2],
            {
                "organization_id": str(org),
                "document_id": str(document["id"]),
                "chunk_id": str(chunk["id"]),
                "chunk_index": 0,
                "index_version": "v1",
                "user_id": str(seeded.first("users")["id"]),
            },
        )
    ]
    nodes = FakeNeo4j(
        [{"id": "1", "labels": ["Document"], "properties": {"organization_id": str(org)}}], []
    )
    data = await export_archive(source, org, seeded.storage, vectors=points, graph=nodes)
    await copy_reference(target, seeded)
    sc = Scenario(source, None, target)  # type: ignore[arg-type]
    sc.operator = await new_operator(target)
    sc.graph = FakeGraph(deletable=1)
    if with_validation:
        sc.job_id = await validated_job(target, sc.store, data, sc.operator)
    return sc, seeded, data


async def _totals(sc: Scenario, org: Any) -> dict[str, int]:
    out: dict[str, int] = {}
    for name, table in T.items():
        if "organization_id" in table.columns:
            out[name] = await sc.count(name, organization_id=org)
    return out


@pytest.fixture(autouse=True)
def _stale(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "portability_job_stale_seconds", 0)


@pytest.mark.parametrize(
    "stage", ["verifying", "creating_organization", "loading", "verifying_import"]
)
async def test_kill_at_every_apply_stage_then_resume(
    db_session: AsyncSession, target: AsyncSession, monkeypatch: pytest.MonkeyPatch, stage: str
) -> None:
    clean, _, _ = await _scenario(db_session, target)
    assert await clean.apply() == "completed"
    expected = await _totals(clean, await clean.org())
    expected_objects = len(clean.store.objects)

    sc, _, _ = await _scenario(db_session, target)
    original = Control.update

    async def dying(self: Control, **values: Any) -> None:
        if values.get("stage") == stage:
            raise Crash
        await original(self, **values)

    with monkeypatch.context() as patch:
        patch.setattr(Control, "update", dying)
        with pytest.raises(Crash):
            await sc.apply()
    assert (await sc.job()).status == "running"
    assert await sc.apply() == "completed"
    org = await sc.org()
    assert await _totals(sc, org) == expected
    assert len(sc.store.objects) == expected_objects
    assert (await sc.rows("organizations", id=org))[0]["lifecycle_state"] == "active"


@pytest.mark.parametrize("call", [1, 2, 5, 10, 20, 40, 70, 100, 130])
async def test_kill_between_load_batches_then_resume(
    db_session: AsyncSession, target: AsyncSession, monkeypatch: pytest.MonkeyPatch, call: int
) -> None:
    clean, _, _ = await _scenario(db_session, target)
    assert await clean.apply() == "completed"
    expected = await _totals(clean, await clean.org())
    sc, _, _ = await _scenario(db_session, target)
    with monkeypatch.context() as patch:
        fail_on_call(patch, call, Crash())
        try:
            await sc.apply()
            crashed = False
        except Crash:
            crashed = True
    if crashed:
        assert await sc.apply() == "completed"
    else:
        assert sc.outcome == "" and (await sc.job()).status == "completed"
    assert await _totals(sc, await sc.org()) == expected


async def test_cancel_then_rollback_leaves_nothing(
    db_session: AsyncSession, target: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    sc, _, _ = await _scenario(db_session, target)
    original = Control.cancel_requested
    calls = {"n": 0}

    async def cancel(self: Control) -> bool:
        calls["n"] += 1
        return calls["n"] > 30 or await original(self)

    monkeypatch.setattr(Control, "cancel_requested", cancel)
    assert await sc.apply() == "failed"
    job = await sc.job()
    assert job.stage == "cancelled" and job.error_message == ia.MESSAGE_CANCELLED
    org = await sc.org()
    await ia.rollback_import(await sc.job(), env=sc.env())
    await _assert_nothing_left(sc, org)


async def test_verification_failure_rolls_back_every_table(
    db_session: AsyncSession, target: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.domains.portability.services.apply import tables as tables_mod

    sc, _, _ = await _scenario(db_session, target)
    real = tables_mod.insert_rows

    async def lossy(session: AsyncSession, table: Any, rows: list[dict[str, Any]]) -> None:
        await real(session, table, [] if table.name == "citations" else rows)

    monkeypatch.setattr(tables_mod, "insert_rows", lossy)
    assert await sc.apply() == "failed"
    assert (await sc.job()).error_message == ia.MESSAGE_VERIFY
    org = await sc.org()
    assert (await _totals(sc, org))["documents"] > 0
    removed = await ia.rollback_import(await sc.job(), env=sc.env())
    assert removed["objects"] >= 1 and removed["graph_nodes"] == 1
    await _assert_nothing_left(sc, org)
    assert sc.recorder.deleted_points and sc.recorder.deleted_points[0][1] == org


async def _assert_nothing_left(sc: Scenario, org: Any) -> None:
    assert await sc.count("organizations", id=org) == 0
    for name, count in (await _totals(sc, org)).items():
        assert count == 0, name
    users = int(
        (await sc.target.execute(select(func.count()).select_from(T["users"]))).scalar_one()
    )
    assert users == 0
    assert not [k for k in sc.store.objects if k.startswith((f"uploads/{org}/", "avatars/"))]
    job = await sc.job()
    assert job.stage == "rolled_back" and job.target_organization_id is None


@pytest.mark.parametrize("call", [1, 2, 3, 4, 6])
async def test_kill_during_validation_then_resume(
    db_session: AsyncSession, target: AsyncSession, monkeypatch: pytest.MonkeyPatch, call: int
) -> None:
    sc, _, data = await _scenario(db_session, target, with_validation=False)
    sc.job_id = await _uploaded(sc, target, data)
    original = iv._update
    seen = {"n": 0}

    async def dying(*args: Any, **kwargs: Any) -> Any:
        seen["n"] += 1
        if seen["n"] == call:
            raise Crash
        return await original(*args, **kwargs)

    from tests.portability_apply_support import validation_env
    from tests.portability_archive_support import PASSPHRASE

    def run() -> Any:
        return iv.run_validation_job(
            organization_id=sc.operator,
            job_id=sc.job_id,
            passphrase=PASSPHRASE,
            env=validation_env(target, sc.store),
        )

    with monkeypatch.context() as patch:
        patch.setattr(iv, "_update", dying)
        with pytest.raises(Crash):
            await run()
    assert (await sc.job()).status == "running"
    assert await run() == "validated"
    assert (await sc.job()).plan_json["ok"] is True


async def _uploaded(sc: Scenario, target: AsyncSession, data: bytes) -> Any:
    import hashlib

    from app.domains.portability.services.import_ import upload

    job = await upload.create_import_job(
        target, organization_id=sc.operator, user_id=None, total_size=len(data)
    )
    await target.commit()
    await upload.append_chunk(
        target, sc.store, organization_id=sc.operator, job_id=job.id, offset=0, data=data
    )
    await upload.finalize_upload(
        target, sc.store, organization_id=sc.operator, job_id=job.id, total_size=len(data),
        sha256=hashlib.sha256(data).hexdigest(),
    )  # fmt: skip
    await target.commit()
    return job.id
