"""Export job workflow and Celery task (R17-04): status, progress, freeze, safe errors."""

from __future__ import annotations

import io
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.application.portability import export_job as ej
from app.application.portability.export_progress import JobProgressSink
from app.domains.portability.archive import ArchiveReader
from app.domains.portability.services import archive_storage, job_guard, org_lifecycle
from app.domains.portability.services.export.options import ExportOptions
from app.models.organization import Organization
from app.models.portability import WorkspacePortabilityJob
from app.workers import portability_tasks as tasks
from tests.portability_archive_support import PASSPHRASE, fast_limits
from tests.portability_export_support import FakeS3, World, make_deps, seed_world, sha


@pytest.fixture
async def world(db_session: AsyncSession) -> World:
    return await seed_world(db_session)


@pytest.fixture(autouse=True)
def test_maintenance(db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch) -> None:
    """The global-cap count uses a maintenance session; tests point it at the test database."""
    monkeypatch.setattr(ej, "_maintenance", lambda: factory_for(db_session)())


def factory_for(session: AsyncSession) -> Any:
    return async_sessionmaker(bind=session.bind, class_=AsyncSession, expire_on_commit=False)


async def new_job(
    session: AsyncSession, world: World, options: ExportOptions | None = None
) -> WorkspacePortabilityJob:
    job = await ej.create_export_job(
        session,
        organization_id=world.org_a,
        user_id=world.user_a,
        options=options or ExportOptions(include_vectors=False, include_graph=False),
    )
    await session.commit()
    return job


async def reload(session: AsyncSession, job_id: UUID) -> WorkspacePortabilityJob:
    session.expire_all()
    row = (
        await session.execute(
            select(WorkspacePortabilityJob).where(WorkspacePortabilityJob.id == job_id)
        )
    ).scalar_one()
    return row


async def run(
    session: AsyncSession,
    world: World,
    job: WorkspacePortabilityJob,
    storage: FakeS3,
    **deps_kwargs: Any,
) -> str:
    return await ej.run_export_job(
        organization_id=world.org_a,
        job_id=job.id,
        passphrase=PASSPHRASE,
        session_factory=factory_for(session),
        deps_factory=lambda _opts: make_deps(session, storage, **deps_kwargs),
    )


async def state_of(session: AsyncSession, org: UUID) -> str:
    session.expire_all()
    value = await org_lifecycle.get_state(session, org)
    assert value is not None
    return value.value


async def test_job_completes_and_uploads(db_session: AsyncSession, world: World) -> None:
    job = await new_job(db_session, world)
    assert (job.kind, job.job_type, job.status) == ("full", "export", "queued")
    assert PASSPHRASE not in str(job.parameters_json)
    storage = FakeS3(world.storage)
    storage.objects[world.key_a("gone.pdf")] = b"present"
    assert await run(db_session, world, job, storage) == "completed"
    row = await reload(db_session, job.id)
    key = archive_storage.archive_object_key(world.org_a, job.id)
    assert row.status == "completed" and row.stage == "completed" and row.error_message is None
    assert row.archive_object_key == key and row.format_version == "2.0"
    data = storage.uploads[key]
    assert row.archive_sha256 == sha(data) and row.artifact_size_bytes == len(data)
    assert row.expires_at is not None and row.completed_at is not None and row.started_at
    assert row.records_processed > 0 and row.progress_json["objects"] == 4
    assert row.artifact_filename == "archive.rxa"
    reader = ArchiveReader(io.BytesIO(data), PASSPHRASE, fast_limits())
    assert reader.verify().source_organization_id == world.org_a
    assert row.warnings_json == [{"message": w} for w in reader.report.warnings]


async def test_second_job_is_refused_while_one_is_active(
    db_session: AsyncSession, world: World
) -> None:
    await new_job(db_session, world)
    with pytest.raises(job_guard.JobAlreadyRunning):
        await new_job(db_session, world)


async def test_cancel_request_stops_the_run(db_session: AsyncSession, world: World) -> None:
    job = await new_job(db_session, world)
    await db_session.execute(
        update(WorkspacePortabilityJob)
        .where(WorkspacePortabilityJob.id == job.id)
        .values(cancel_requested_at=datetime.now(UTC))
    )
    await db_session.commit()
    storage = FakeS3(world.storage)
    assert await run(db_session, world, job, storage) == "failed"
    row = await reload(db_session, job.id)
    assert row.status == "failed" and row.stage == "cancelled"
    assert row.error_message == ej.MESSAGE_CANCELLED
    assert storage.uploads == {}


async def test_strict_failure_is_safe_and_uploads_nothing(
    db_session: AsyncSession, world: World
) -> None:
    job = await new_job(
        db_session, world, ExportOptions(strict=True, include_vectors=False, include_graph=False)
    )
    storage = FakeS3(world.storage)
    assert await run(db_session, world, job, storage) == "failed"
    row = await reload(db_session, job.id)
    assert row.error_message == ej.MESSAGE_STRICT and row.status == "failed"
    assert "uploads/" not in (row.error_message or "")
    assert storage.uploads == {}


async def test_upload_failure_discards_and_reports(db_session: AsyncSession, world: World) -> None:
    job = await new_job(db_session, world)
    storage = FakeS3(world.storage)
    storage.fail_upload = True
    assert await run(db_session, world, job, storage) == "failed"
    row = await reload(db_session, job.id)
    assert row.error_message == ej.MESSAGE_UPLOAD
    assert storage.deleted == [archive_storage.archive_object_key(world.org_a, job.id)]


async def test_missing_storage_client_fails_upload(db_session: AsyncSession, world: World) -> None:
    job = await new_job(
        db_session, world, ExportOptions(include_objects=False, include_vectors=False)
    )
    result = await ej.run_export_job(
        organization_id=world.org_a,
        job_id=job.id,
        passphrase=PASSPHRASE,
        session_factory=factory_for(db_session),
        deps_factory=lambda _o: make_deps(db_session, None),
    )
    assert result == "failed"
    assert (await reload(db_session, job.id)).error_message == ej.MESSAGE_UPLOAD


async def test_complete_failure_discards_the_upload(
    db_session: AsyncSession, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def boom(*_a: Any, **_k: Any) -> None:
        raise RuntimeError("db down with secret-detail")

    monkeypatch.setattr(ej, "_complete", boom)
    job = await new_job(db_session, world)
    storage = FakeS3(world.storage)
    assert await run(db_session, world, job, storage) == "failed"
    row = await reload(db_session, job.id)
    assert row.error_message == ej.MESSAGE_FAILED and "secret-detail" not in row.error_message
    assert storage.deleted and not storage.uploads


async def test_discard_failure_is_swallowed(
    db_session: AsyncSession, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.clients import object_storage

    async def boom(*_a: Any, **_k: Any) -> None:
        raise ConnectionError("x")

    monkeypatch.setattr(object_storage, "delete_object", boom)
    await ej._discard(object(), "k")


async def test_fail_update_failure_is_swallowed(
    db_session: AsyncSession, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def boom(*_a: Any, **_k: Any) -> None:
        raise RuntimeError("x")

    monkeypatch.setattr(ej, "_update", boom)
    await ej._fail(factory_for(db_session), world.org_a, uuid4(), "m", "failed")


async def test_freeze_is_released_after_success(db_session: AsyncSession, world: World) -> None:
    seen: list[str] = []

    class Spy(FakeS3):
        def get_object(self, **kwargs: Any) -> dict[str, Any]:

            seen.append("called")
            return super().get_object(**kwargs)

    job = await new_job(
        db_session,
        world,
        ExportOptions(freeze=True, include_vectors=False, include_graph=False),
    )
    storage = Spy(world.storage)
    storage.objects[world.key_a("gone.pdf")] = b"present"
    assert await run(db_session, world, job, storage) == "completed"
    assert seen and await state_of(db_session, world.org_a) == "active"


async def test_freeze_sets_read_only_during_the_run(
    db_session: AsyncSession, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    states: list[str] = []
    real = ej._upload

    async def spy(client: Any, path: str, key: str) -> None:
        states.append(await state_of(db_session, world.org_a))
        await real(client, path, key)

    monkeypatch.setattr(ej, "_upload", spy)
    job = await new_job(
        db_session, world, ExportOptions(freeze=True, include_vectors=False, include_graph=False)
    )
    assert await run(db_session, world, job, FakeS3(world.storage)) == "completed"
    assert states == ["read_only"]
    assert await state_of(db_session, world.org_a) == "active"


async def test_freeze_is_released_on_failure(db_session: AsyncSession, world: World) -> None:
    job = await new_job(
        db_session,
        world,
        ExportOptions(freeze=True, strict=True, include_vectors=False, include_graph=False),
    )
    assert await run(db_session, world, job, FakeS3(world.storage)) == "failed"
    assert await state_of(db_session, world.org_a) == "active"


async def test_freeze_leaves_an_already_read_only_org_alone(
    db_session: AsyncSession, world: World
) -> None:
    await org_lifecycle.set_read_only(db_session, world.org_a)
    await db_session.commit()
    job = await new_job(
        db_session, world, ExportOptions(freeze=True, include_vectors=False, include_graph=False)
    )
    storage = FakeS3(world.storage)
    storage.objects[world.key_a("gone.pdf")] = b"present"
    assert await run(db_session, world, job, storage) == "completed"
    assert await state_of(db_session, world.org_a) == "read_only"


async def test_release_failure_is_logged_not_raised(
    db_session: AsyncSession, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def boom(*_a: Any, **_k: Any) -> None:
        raise RuntimeError("x")

    monkeypatch.setattr(org_lifecycle, "release_read_only", boom)
    await ej._release(factory_for(db_session), world.org_a)


@pytest.mark.parametrize("status", ["running", "completed", "failed"])
async def test_only_queued_jobs_start(db_session: AsyncSession, world: World, status: str) -> None:
    job = await new_job(db_session, world)
    await db_session.execute(
        update(WorkspacePortabilityJob)
        .where(WorkspacePortabilityJob.id == job.id)
        .values(status=status)
    )
    await db_session.commit()
    assert await run(db_session, world, job, FakeS3()) == "skipped"


async def test_unknown_or_foreign_job_is_skipped(db_session: AsyncSession, world: World) -> None:
    storage = FakeS3()
    job = await new_job(db_session, world)
    other = await ej.run_export_job(
        organization_id=world.org_b,
        job_id=job.id,
        passphrase=PASSPHRASE,
        session_factory=factory_for(db_session),
        deps_factory=lambda _o: make_deps(db_session, storage),
    )
    assert other == "skipped"
    missing = await ej.run_export_job(
        organization_id=world.org_a,
        job_id=uuid4(),
        passphrase=PASSPHRASE,
        session_factory=factory_for(db_session),
    )
    assert missing == "skipped"


async def test_busy_when_the_instance_cap_is_reached(
    db_session: AsyncSession, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.core.config import settings

    monkeypatch.setattr(settings, "portability_max_concurrent_jobs", 1)
    db_session.add(
        WorkspacePortabilityJob(
            organization_id=world.org_b,
            job_type="export",
            kind="full",
            status="running",
            requested_sections_json=[],
            parameters_json={},
        )
    )
    await db_session.commit()
    job = await new_job(db_session, world)
    assert await run(db_session, world, job, FakeS3()) == "busy"
    assert (await reload(db_session, job.id)).status == "queued"


async def test_default_session_factory_is_the_app_one(
    db_session: AsyncSession, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.db import session as db_module

    monkeypatch.setattr(db_module, "SessionLocal", factory_for(db_session))
    job = await new_job(db_session, world)
    result = await ej.run_export_job(
        organization_id=world.org_a,
        job_id=job.id,
        passphrase=PASSPHRASE,
        deps_factory=lambda _o: make_deps(db_session, FakeS3(world.storage)),
    )
    assert result == "completed"
    await ej.fail_unopened_job(world.org_a, job.id)
    assert (await reload(db_session, job.id)).error_message == ej.MESSAGE_ENVELOPE


async def test_fail_unopened_job_marks_failed(db_session: AsyncSession, world: World) -> None:
    job = await new_job(db_session, world)
    await ej.fail_unopened_job(world.org_a, job.id, session_factory=factory_for(db_session))
    row = await reload(db_session, job.id)
    assert row.status == "failed" and row.error_message == ej.MESSAGE_ENVELOPE


def test_default_deps_use_the_shared_clients(monkeypatch: pytest.MonkeyPatch) -> None:
    import app.clients.object_storage_client as storage_client
    import app.clients.qdrant_client as qdrant
    from app.domains.portability.services.export import graph

    sentinel = object()
    monkeypatch.setattr(storage_client, "get_object_storage_client", lambda: sentinel)
    monkeypatch.setattr(qdrant, "get_async_search_client", lambda: sentinel)
    monkeypatch.setattr(graph, "graph_driver", lambda: sentinel)
    full = ej.default_deps(ExportOptions())
    assert full.storage_client is sentinel and full.qdrant_client is sentinel
    assert full.graph_driver is sentinel and full.batch_size >= 10
    bare = ej.default_deps(ExportOptions(include_vectors=False, include_graph=False))
    assert bare.qdrant_client is None and bare.graph_driver is None


def test_options_parameters_round_trip() -> None:
    from app.domains.portability.services.export.options import options_from_parameters

    options = ExportOptions(
        strict=True,
        freeze=True,
        include_objects=False,
        include_vectors=False,
        include_graph=False,
        exclude_evaluation_results=True,
        date_from=datetime(2026, 1, 1, tzinfo=UTC),
        date_to=datetime(2026, 2, 1, tzinfo=UTC),
        date_scopes=frozenset({"usage"}),
    )
    assert options_from_parameters(ej.options_parameters(options)) == options
    assert options_from_parameters({}) == ExportOptions()


async def test_progress_sink_publishes_and_reads_cancel(
    db_session: AsyncSession, world: World
) -> None:
    job = await new_job(db_session, world)
    sink = JobProgressSink(factory_for(db_session), world.org_a, job.id)
    assert not await sink.cancel_requested()
    await sink.publish("tables", {"rows": 7, "tables_done": 2})
    row = await reload(db_session, job.id)
    assert (row.stage, row.records_processed) == ("tables", 7)
    assert row.checkpoint_json == {"stage": "tables", "tables_done": 2}
    await db_session.execute(
        update(WorkspacePortabilityJob)
        .where(WorkspacePortabilityJob.id == job.id)
        .values(cancel_requested_at=datetime.now(UTC))
    )
    await db_session.commit()
    assert await sink.cancel_requested()


# ----------------------------------------------------------------------------- task


async def test_task_opens_the_envelope_and_runs(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.domains.portability.services.export.passphrase import seal_passphrase

    seen: dict[str, Any] = {}

    async def fake_run(**kwargs: Any) -> str:
        seen.update(kwargs)
        return "completed"

    monkeypatch.setattr(ej, "run_export_job", fake_run)
    org, job = uuid4(), uuid4()
    out = await tasks._export_async(str(org), str(job), seal_passphrase(PASSPHRASE))
    assert out == "completed" and seen["passphrase"] == PASSPHRASE
    assert (seen["organization_id"], seen["job_id"]) == (org, job)


async def test_task_fails_the_job_on_a_bad_envelope(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[UUID, UUID]] = []

    async def fake_fail(org: UUID, job: UUID) -> None:
        calls.append((org, job))

    monkeypatch.setattr(ej, "fail_unopened_job", fake_fail)
    org, job = uuid4(), uuid4()
    assert await tasks._export_async(str(org), str(job), "garbage") == "failed"
    assert calls == [(org, job)]


def test_task_retries_when_busy(monkeypatch: pytest.MonkeyPatch) -> None:
    async def busy(*_a: Any) -> str:
        return "busy"

    class Retry(Exception):
        pass

    captured: dict[str, Any] = {}

    def fake_retry(**kwargs: Any) -> Retry:
        captured.update(kwargs)
        return Retry()

    monkeypatch.setattr(tasks, "_export_async", busy)
    monkeypatch.setattr(tasks.run_export, "retry", fake_retry)
    with pytest.raises(Retry):
        tasks.run_export.run(organization_id="o", job_id="j", passphrase_envelope="e")
    assert captured == {"countdown": 60, "max_retries": 30}


def test_task_returns_the_outcome(monkeypatch: pytest.MonkeyPatch) -> None:
    async def done(*_a: Any) -> str:
        return "completed"

    monkeypatch.setattr(tasks, "_export_async", done)
    assert tasks.run_export.run(organization_id="o", job_id="j", passphrase_envelope="e") == (
        "completed"
    )


def test_enqueue_seals_the_passphrase(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.domains.portability.services.export.passphrase import open_passphrase

    sent: dict[str, Any] = {}
    monkeypatch.setattr(tasks.run_export, "apply_async", lambda **kw: sent.update(kw))
    org, job = uuid4(), uuid4()
    tasks.enqueue_export(organization_id=org, job_id=job, passphrase=PASSPHRASE)
    kwargs = sent["kwargs"]
    assert PASSPHRASE not in str(kwargs)
    assert open_passphrase(kwargs["passphrase_envelope"]) == PASSPHRASE
    assert (kwargs["organization_id"], kwargs["job_id"]) == (str(org), str(job))


def test_task_is_routed_to_the_portability_queue() -> None:
    from app.core.config import settings
    from app.workers.celery_app import TASK_ROUTES

    assert TASK_ROUTES["portability.export.run"]["queue"] == settings.celery_queue_portability
    assert Organization is not None  # imported for the model registry
