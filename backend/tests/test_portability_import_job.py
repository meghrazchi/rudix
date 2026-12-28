"""Validation job workflow, F186 routing, and the Celery task (R17-06)."""

from __future__ import annotations

import hashlib
import json
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.application.portability import import_validate as iv
from app.core.config import settings
from app.domains.portability.services import job_guard
from app.domains.portability.services.import_ import upload
from app.domains.portability.services.import_.compat import load_target_schema
from app.models.portability import WorkspacePortabilityJob
from app.workers import portability_import_tasks as tasks
from tests.portability_archive_support import PASSPHRASE, fast_limits
from tests.portability_export_support import World, seed_world
from tests.portability_import_support import (
    FakeStore,
    export_org,
    scanner,
    target_db,
)


@pytest.fixture(autouse=True)
def small_parts(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "portability_upload_min_part_bytes", 1)


@pytest.fixture
async def world(db_session: AsyncSession) -> World:
    return await seed_world(db_session)


def make_env(
    session: AsyncSession, target: AsyncSession, store: FakeStore | None
) -> iv.ValidationEnv:
    @asynccontextmanager
    async def read() -> Any:
        yield target

    return iv.ValidationEnv(
        session_factory=async_sessionmaker(bind=session.bind, expire_on_commit=False),
        read_factory=read,
        storage_client=store,
        limits=fast_limits(),
        schema=load_target_schema(),
        bypass_check=lambda: True,
    )


async def upload_bytes(
    session: AsyncSession, store: FakeStore, org: UUID, data: bytes, *, piece: int = 4096
) -> UUID:
    job = await upload.create_import_job(
        session, organization_id=org, user_id=None, total_size=len(data)
    )
    await session.commit()
    for offset in range(0, len(data), piece):
        await upload.append_chunk(
            session,
            store,
            organization_id=org,
            job_id=job.id,
            offset=offset,
            data=data[offset : offset + piece],
        )
    await upload.finalize_upload(
        session,
        store,
        organization_id=org,
        job_id=job.id,
        total_size=len(data),
        sha256=hashlib.sha256(data).hexdigest(),
    )
    await session.commit()
    return job.id


async def reload(session: AsyncSession, job_id: UUID) -> WorkspacePortabilityJob:
    session.expire_all()
    return (
        await session.execute(
            select(WorkspacePortabilityJob).where(WorkspacePortabilityJob.id == job_id)
        )
    ).scalar_one()


@pytest.fixture(autouse=True)
def fake_scanner(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.domains.portability.services.import_ import malware

    monkeypatch.setattr(malware, "MalwareScanService", lambda: scanner())


@pytest.fixture
async def target(sqlite_template_db: Path, tmp_path: Path) -> Any:
    async for session in target_db(sqlite_template_db, tmp_path):
        yield session


async def test_validation_job_plans_and_can_be_retried(
    db_session: AsyncSession, world: World, target: AsyncSession
) -> None:
    store = FakeStore()
    data = await export_org(db_session, world)
    job_id = await upload_bytes(db_session, store, world.org_a, data)
    env = make_env(db_session, target, store)
    wrong = await iv.run_validation_job(
        organization_id=world.org_a, job_id=job_id, passphrase="not the passphrase", env=env
    )
    job = await reload(db_session, job_id)
    assert wrong == "validation_failed" and job.stage == "failed"
    assert job.validation_errors_json[0]["code"] == "archive_decrypt_failed"
    assert job.error_message and job.plan_json and job.plan_json["ok"] is False
    # the upload is kept, so the owner can try the right passphrase
    outcome = await iv.run_validation_job(
        organization_id=world.org_a, job_id=job_id, passphrase=PASSPHRASE, env=env
    )
    job = await reload(db_session, job_id)
    assert outcome == "validated" and (job.status, job.stage) == ("validated", "planned")
    assert job.error_message is None and job.format_version == "2.0"
    assert job.plan_json and job.plan_json["plan"]["id_mode"] == "preserve"
    assert job.records_processed > 0 and job.completed_at is not None
    assert job.progress_json and job.progress_json["upload"]["complete"] is True
    assert PASSPHRASE not in json.dumps(job.plan_json)
    # validating again is allowed (a validated plan can be recomputed)
    again = await iv.run_validation_job(
        organization_id=world.org_a, job_id=job_id, passphrase=PASSPHRASE, env=env
    )
    assert again == "validated"


async def test_f186_artifact_is_routed_to_the_legacy_path(
    db_session: AsyncSession, world: World, target: AsyncSession
) -> None:
    from app.domains.admin.services.portability_service import EXPORT_SCHEMA_VERSION

    store = FakeStore()
    artifact = json.dumps({"schema_version": EXPORT_SCHEMA_VERSION, "sections": {}}).encode()
    job_id = await upload_bytes(db_session, store, world.org_a, artifact)
    outcome = await iv.run_validation_job(
        organization_id=world.org_a,
        job_id=job_id,
        passphrase="unused",
        env=make_env(db_session, target, store),
    )
    job = await reload(db_session, job_id)
    assert outcome == "validated" and job.stage == "planned"
    assert job.plan_json and job.plan_json["route"] == "legacy_v1" and job.plan_json["plan"] is None
    assert job.format_version == "f186-v1"


async def test_damaged_upload_is_refused(
    db_session: AsyncSession, world: World, target: AsyncSession
) -> None:
    store = FakeStore()
    job_id = await upload_bytes(db_session, store, world.org_a, b"x" * 100)
    await db_session.execute(
        update(WorkspacePortabilityJob)
        .where(WorkspacePortabilityJob.id == job_id)
        .values(archive_sha256="0" * 64)
    )
    await db_session.commit()
    outcome = await iv.run_validation_job(
        organization_id=world.org_a,
        job_id=job_id,
        passphrase=PASSPHRASE,
        env=make_env(db_session, target, store),
    )
    job = await reload(db_session, job_id)
    assert outcome == "validation_failed" and job.error_message == iv.MESSAGE_UPLOAD
    # parts that vanished after finalize are reported the same way
    store.objects.clear()
    outcome = await iv.run_validation_job(
        organization_id=world.org_a,
        job_id=job_id,
        passphrase=PASSPHRASE,
        env=make_env(db_session, target, store),
    )
    assert outcome == "validation_failed"


async def test_job_that_cannot_start(
    db_session: AsyncSession,
    world: World,
    target: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = FakeStore()
    env = make_env(db_session, target, store)
    # not an upload that was finalized
    job = await upload.create_import_job(
        db_session, organization_id=world.org_a, user_id=None, total_size=10
    )
    await db_session.commit()
    kwargs: dict[str, Any] = {"organization_id": world.org_a, "passphrase": "p", "env": env}
    assert await iv.run_validation_job(job_id=job.id, **kwargs) == "skipped"
    assert await iv.run_validation_job(job_id=uuid4(), **kwargs) == "skipped"
    job_id = await upload_bytes(db_session, store, world.org_b, b"y" * 10)
    kwargs["organization_id"] = world.org_b
    monkeypatch.setattr(job_guard, "may_start", _false)
    assert await iv.run_validation_job(job_id=job_id, **kwargs) == "busy"


async def _false(*_a: Any, **_k: Any) -> bool:
    return False


async def test_cancel_and_unexpected_errors(
    db_session: AsyncSession,
    world: World,
    target: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = FakeStore()
    data = await export_org(db_session, world)
    job_id = await upload_bytes(db_session, store, world.org_a, data)
    env = make_env(db_session, target, store)
    kwargs: dict[str, Any] = {
        "organization_id": world.org_a,
        "job_id": job_id,
        "passphrase": PASSPHRASE,
        "env": env,
    }
    calls = {"n": 0}

    async def cancel_later(self: Any) -> bool:
        calls["n"] += 1
        return calls["n"] > 2

    original = iv.JobProgressSink.cancel_requested
    monkeypatch.setattr(iv.JobProgressSink, "cancel_requested", cancel_later)
    assert await iv.run_validation_job(**kwargs) == "failed"
    job = await reload(db_session, job_id)
    assert (job.status, job.stage, job.error_message) == (
        "failed",
        "cancelled",
        iv.MESSAGE_CANCELLED,
    )
    monkeypatch.setattr(iv.JobProgressSink, "cancel_requested", original)
    job_id = await upload_bytes(db_session, store, world.org_b, data)
    kwargs["organization_id"], kwargs["job_id"] = world.org_b, job_id

    async def boom(*_a: Any, **_k: Any) -> Any:
        raise RuntimeError("secret detail")

    monkeypatch.setattr(iv, "validate_archive", boom)
    assert await iv.run_validation_job(**kwargs) == "validation_failed"
    job = await reload(db_session, job_id)
    assert job.error_message == iv.MESSAGE_FAILED and "secret" not in (job.error_message or "")

    async def broken_update(*_a: Any, **_k: Any) -> None:
        raise RuntimeError("db down")

    monkeypatch.setattr(iv, "_update", broken_update)
    await iv._fail(env, world.org_a, job_id, "m", "failed")  # logged, never raised


async def test_unopened_envelope_leaves_a_safe_note(
    db_session: AsyncSession, world: World, target: AsyncSession
) -> None:
    store = FakeStore()
    job_id = await upload_bytes(db_session, store, world.org_a, b"z" * 10)
    await iv.fail_unopened_validation(world.org_a, job_id, env=make_env(db_session, target, store))
    job = await reload(db_session, job_id)
    assert job.error_message == iv.MESSAGE_ENVELOPE


def test_default_env_builds_from_settings() -> None:
    env = iv.default_env()
    assert env.schema.head and env.limits.max_entries > 0


# ----- task -------------------------------------------------------------------------------


async def test_task_opens_the_envelope_and_runs(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.domains.portability.services.export.passphrase import seal_passphrase

    seen: dict[str, Any] = {}

    async def fake_run(**kwargs: Any) -> str:
        seen.update(kwargs)
        return "validated"

    monkeypatch.setattr(iv, "run_validation_job", fake_run)
    org, job = uuid4(), uuid4()
    out = await tasks._validate_async(str(org), str(job), seal_passphrase(PASSPHRASE))
    assert out == "validated" and seen["passphrase"] == PASSPHRASE
    assert (seen["organization_id"], seen["job_id"]) == (org, job)


async def test_task_notes_a_bad_envelope(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[UUID, UUID]] = []

    async def fake_fail(org: UUID, job: UUID) -> None:
        calls.append((org, job))

    monkeypatch.setattr(iv, "fail_unopened_validation", fake_fail)
    org, job = uuid4(), uuid4()
    assert await tasks._validate_async(str(org), str(job), "garbage") == "validation_failed"
    assert calls == [(org, job)]


def test_task_retries_when_busy_and_returns_outcomes(monkeypatch: pytest.MonkeyPatch) -> None:
    class Retry(Exception):
        pass

    captured: dict[str, Any] = {}

    def fake_retry(**kwargs: Any) -> Retry:
        captured.update(kwargs)
        return Retry()

    async def busy(*_a: Any) -> str:
        return "busy"

    monkeypatch.setattr(tasks, "_validate_async", busy)
    monkeypatch.setattr(tasks.run_import_validation, "retry", fake_retry)
    with pytest.raises(Retry):
        tasks.run_import_validation.run(organization_id="o", job_id="j", passphrase_envelope="e")
    assert captured == {"countdown": 60, "max_retries": 30}

    async def done(*_a: Any) -> str:
        return "validated"

    monkeypatch.setattr(tasks, "_validate_async", done)
    assert (
        tasks.run_import_validation.run(organization_id="o", job_id="j", passphrase_envelope="e")
        == "validated"
    )


def test_enqueue_seals_the_passphrase_and_routes_to_the_portability_queue(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.core.config import settings
    from app.domains.portability.services.export.passphrase import open_passphrase
    from app.workers.celery_app import TASK_ROUTES

    sent: dict[str, Any] = {}
    monkeypatch.setattr(tasks.run_import_validation, "apply_async", lambda **kw: sent.update(kw))
    org, job = uuid4(), uuid4()
    tasks.enqueue_import_validation(organization_id=org, job_id=job, passphrase=PASSPHRASE)
    kwargs = sent["kwargs"]
    assert PASSPHRASE not in str(kwargs)
    assert open_passphrase(kwargs["passphrase_envelope"]) == PASSPHRASE
    assert TASK_ROUTES["portability.import.validate"]["queue"] == settings.celery_queue_portability


async def test_cancel_before_the_first_stage(
    db_session: AsyncSession,
    world: World,
    target: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = FakeStore()
    data = await export_org(db_session, world)
    job_id = await upload_bytes(db_session, store, world.org_a, data)

    async def always(self: Any) -> bool:
        return True

    monkeypatch.setattr(iv.JobProgressSink, "cancel_requested", always)
    outcome = await iv.run_validation_job(
        organization_id=world.org_a,
        job_id=job_id,
        passphrase=PASSPHRASE,
        env=make_env(db_session, target, store),
    )
    assert outcome == "failed"
    assert (await reload(db_session, job_id)).stage == "cancelled"
