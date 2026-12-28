"""Regression tests for the export review findings (R17-04): cap count, cancel, busy."""

from __future__ import annotations

import asyncio
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.portability import export_job as ej
from app.domains.portability.services import archive_storage, job_guard
from app.domains.portability.services.export.options import ExportOptions
from app.workers import portability_tasks as tasks
from tests.portability_archive_support import PASSPHRASE
from tests.portability_export_support import FakeS3, World, make_deps, seed_world
from tests.test_portability_export_job import factory_for, new_job, reload, run, state_of

REAL_MAINTENANCE = ej._maintenance


@pytest.fixture
async def world(db_session: AsyncSession) -> World:
    return await seed_world(db_session)


@pytest.fixture(autouse=True)
def test_maintenance(db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ej, "_maintenance", lambda: factory_for(db_session)())


async def test_cap_count_runs_in_a_maintenance_session_not_a_tenant_one(
    db_session: AsyncSession, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """workspace_portability_jobs is strict-RLS: a tenant-bound count sees only one org."""
    real = factory_for(db_session)
    maintenance_sessions: list[Any] = []
    counted_with: list[Any] = []
    original = job_guard.may_start

    def maintenance() -> Any:
        session = real()
        maintenance_sessions.append(session)
        return session

    async def spy(session: Any, **kwargs: Any) -> bool:
        counted_with.append(session)
        return await original(session, **kwargs)

    monkeypatch.setattr(job_guard, "may_start", spy)
    job = await new_job(db_session, world)
    outcome = await ej.run_export_job(
        organization_id=world.org_a,
        job_id=job.id,
        passphrase=PASSPHRASE,
        session_factory=real,
        deps_factory=lambda _o: make_deps(db_session, FakeS3(world.storage)),
        maintenance_factory=maintenance,
    )
    assert outcome == "completed"
    assert len(counted_with) == 1 and counted_with[0] is maintenance_sessions[0]


async def test_default_maintenance_factory_is_the_maintenance_session(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.db import session as db_module

    sentinel = object()
    monkeypatch.setattr(db_module, "maintenance_session", lambda: sentinel)
    assert REAL_MAINTENANCE() is sentinel


async def test_cancelled_task_fails_the_job_and_discards_the_archive(
    db_session: AsyncSession, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:

    discarded: list[str] = []

    async def cancelled_upload(*_a: Any) -> None:
        raise asyncio.CancelledError

    async def discard(_client: Any, key: str) -> None:
        discarded.append(key)

    monkeypatch.setattr(ej, "_upload", cancelled_upload)
    monkeypatch.setattr(ej, "_discard", discard)
    job = await new_job(
        db_session, world, ExportOptions(freeze=True, include_vectors=False, include_graph=False)
    )
    with pytest.raises(asyncio.CancelledError):
        await run(db_session, world, job, FakeS3(world.storage))
    row = await reload(db_session, job.id)
    assert (row.status, row.stage, row.error_message) == (
        "failed",
        "cancelled",
        ej.MESSAGE_CANCELLED,
    )
    assert discarded == [archive_storage.archive_object_key(world.org_a, job.id)]
    assert await state_of(db_session, world.org_a) == "active"  # the freeze is released


async def test_cancel_before_any_upload_discards_nothing(
    db_session: AsyncSession, world: World
) -> None:

    def boom(_options: ExportOptions) -> Any:
        raise asyncio.CancelledError

    job = await new_job(db_session, world)
    with pytest.raises(asyncio.CancelledError):
        await ej.run_export_job(
            organization_id=world.org_a,
            job_id=job.id,
            passphrase=PASSPHRASE,
            session_factory=factory_for(db_session),
            deps_factory=boom,
        )
    assert (await reload(db_session, job.id)).stage == "cancelled"


def test_exhausted_busy_retries_fail_the_job(monkeypatch: pytest.MonkeyPatch) -> None:
    from celery.exceptions import MaxRetriesExceededError

    failed: list[tuple[UUID, UUID, str, str]] = []

    async def busy(*_a: Any) -> str:
        return "busy"

    async def fail_job(org: UUID, job: UUID, message: str, code: str) -> None:
        failed.append((org, job, message, code))

    def exhausted(**_kwargs: Any) -> Exception:
        return MaxRetriesExceededError()

    def raiser(**kwargs: Any) -> Any:
        raise exhausted(**kwargs)

    monkeypatch.setattr(tasks, "_export_async", busy)
    monkeypatch.setattr(tasks.run_export, "retry", raiser)
    monkeypatch.setattr(ej, "fail_job", fail_job)
    org, job = uuid4(), uuid4()
    out = tasks.run_export.run(organization_id=str(org), job_id=str(job), passphrase_envelope="e")
    assert out == "failed"
    assert failed == [(org, job, ej.MESSAGE_BUSY, "busy")]


async def test_fail_job_marks_a_queued_job_failed(db_session: AsyncSession, world: World) -> None:
    job = await new_job(db_session, world)
    await ej.fail_job(
        world.org_a, job.id, ej.MESSAGE_BUSY, "busy", session_factory=factory_for(db_session)
    )
    row = await reload(db_session, job.id)
    assert (row.status, row.error_message) == ("failed", ej.MESSAGE_BUSY)


async def test_fail_job_default_factory(
    db_session: AsyncSession, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.db import session as db_module

    monkeypatch.setattr(db_module, "SessionLocal", factory_for(db_session))
    job = await new_job(db_session, world)
    await ej.fail_job(world.org_a, job.id, ej.MESSAGE_BUSY, "busy")
    assert (await reload(db_session, job.id)).status == "failed"
