"""Archive storage, retention, job guard and queue wiring (1.7.0, R17-03)."""

from __future__ import annotations

import io
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.domains.portability.services import archive_storage as st
from app.domains.portability.services import job_guard, retention
from app.models.organization import Organization
from app.models.portability import WorkspacePortabilityJob
from app.workers.celery_app import BEAT_SCHEDULE, TASK_ROUTES
from app.workers.pools import default_pool_queues
from app.workers.queues import task_queue_names

ORG = UUID("11111111-1111-1111-1111-111111111111")
JOB = UUID("22222222-2222-2222-2222-222222222222")
SIZE = 1000


# ------------------------------------------------------------------------ keys


def test_key_builders() -> None:
    prefix = f"portability/{ORG}/{JOB}/"
    assert st.job_prefix(ORG, JOB) == prefix
    assert st.archive_object_key(ORG, JOB) == prefix + "archive.rxa"
    assert st.upload_object_key(ORG, JOB) == prefix + "upload.rxa"
    assert st.is_portability_key(prefix + "archive.rxa", ORG)
    assert not st.is_portability_key(prefix + "archive.rxa", uuid4())
    assert not st.is_portability_key("documents/x", ORG)


def test_expiry_uses_the_setting(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "portability_archive_expiry_days", 3)
    now = datetime(2026, 1, 1, tzinfo=UTC)
    assert st.expiry_from(now) == now + timedelta(days=3)
    assert st.expiry_from() > datetime.now(UTC)


# ----------------------------------------------------------------------- ranges


@pytest.mark.parametrize(
    ("header", "expected"),
    [
        (None, None),
        ("bytes=0-99", (0, 99)),
        ("bytes=10-", (10, 999)),
        ("bytes=-100", (900, 999)),
        ("bytes=-5000", (0, 999)),
        ("bytes=990-5000", (990, 999)),
        (" bytes=0-0 ", (0, 0)),
        # ignored (whole object): malformed, multiple, wrong unit, reversed, empty
        ("bytes=0-1,5-6", None),
        ("items=0-1", None),
        ("bytes=abc", None),
        ("bytes=-", None),
        ("bytes=9-3", None),
        ("", None),
    ],
)
def test_parse_range(header: str | None, expected: tuple[int, int] | None) -> None:
    parsed = st.parse_range(header, SIZE)
    assert (None if parsed is None else (parsed.start, parsed.end)) == expected


@pytest.mark.parametrize("header", ["bytes=1000-", "bytes=2000-2100", "bytes=-0"])
def test_unsatisfiable_ranges(header: str) -> None:
    with pytest.raises(st.RangeNotSatisfiable) as raised:
        st.parse_range(header, SIZE)
    assert raised.value.size == SIZE


def test_suffix_range_on_empty_object_is_unsatisfiable() -> None:
    with pytest.raises(st.RangeNotSatisfiable):
        st.parse_range("bytes=-5", 0)


def test_download_headers() -> None:
    full = st.download_headers(SIZE, None)
    assert full["Content-Length"] == "1000" and "Content-Range" not in full
    assert full["Accept-Ranges"] == "bytes" and full["Cache-Control"] == "private, no-store"
    part = st.download_headers(SIZE, st.ByteRange(10, 19))
    assert part["Content-Length"] == "10" and part["Content-Range"] == "bytes 10-19/1000"
    assert st.ByteRange(10, 19).length == 10


# --------------------------------------------------------------------- download


class _Body(io.BytesIO):
    closed_flag = False

    def close(self) -> None:
        self.closed_flag = True
        super().close()


class FakeClient:
    """The slice of the boto3 client the helpers use."""

    def __init__(self, objects: dict[str, bytes] | None = None, page: int = 1000) -> None:
        self.objects = dict(objects or {})
        self.page = page
        self.bodies: list[_Body] = []
        self.deleted: list[str] = []
        self.fail_delete = False

    def head_object(self, *, Bucket: str, Key: str) -> dict[str, Any]:
        if Key not in self.objects:
            error = Exception("missing")
            error.response = {"Error": {"Code": "404"}}  # type: ignore[attr-defined]
            raise error
        return {"ContentLength": len(self.objects[Key])}

    def get_object(self, *, Bucket: str, Key: str, Range: str | None = None) -> dict[str, Any]:
        data = self.objects[Key]
        if Range:
            start, end = Range.removeprefix("bytes=").split("-")
            data = data[int(start) : int(end) + 1]
        body = _Body(data)
        self.bodies.append(body)
        return {"Body": body}

    def list_objects_v2(self, **kwargs: Any) -> dict[str, Any]:
        after = kwargs.get("ContinuationToken", "")
        keys = sorted(k for k in self.objects if k.startswith(kwargs["Prefix"]) and k > after)
        chunk = keys[: self.page]
        result: dict[str, Any] = {"Contents": [{"Key": k} for k in chunk]}
        if len(keys) > self.page:
            result.update(IsTruncated=True, NextContinuationToken=chunk[-1])
        return result

    def delete_object(self, *, Bucket: str, Key: str) -> None:
        if self.fail_delete:
            raise RuntimeError("storage down")
        self.objects.pop(Key, None)
        self.deleted.append(Key)


async def _collect(download: st.ArchiveDownload) -> bytes:
    return b"".join([chunk async for chunk in download.chunks])


@pytest.mark.asyncio
async def test_download_whole_object_and_range(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "portability_download_chunk_bytes", 4096)
    data = bytes(range(256)) * 4
    client = FakeClient({"k": data})
    whole = await st.open_download(client, "k", None)
    assert whole.status_code == 200 and whole.headers["Content-Length"] == "1024"
    assert await _collect(whole) == data
    assert client.bodies[0].closed_flag

    part = await st.open_download(client, "k", "bytes=10-19")
    assert part.status_code == 206
    assert part.headers["Content-Range"] == "bytes 10-19/1024"
    assert await _collect(part) == data[10:20]

    ignored = await st.open_download(client, "k", "bytes=0-1,4-5")
    assert ignored.status_code == 200


@pytest.mark.asyncio
async def test_download_errors() -> None:
    client = FakeClient({"k": b"abc"})
    with pytest.raises(st.ArchiveNotFound):
        await st.open_download(client, "missing", None)
    with pytest.raises(st.RangeNotSatisfiable):
        await st.open_download(client, "k", "bytes=10-")

    def boom(**_: Any) -> dict[str, Any]:
        raise RuntimeError("boom")

    client.head_object = boom  # type: ignore[method-assign]
    with pytest.raises(RuntimeError):
        await st.open_download(client, "k", None)


def test_is_missing_variants() -> None:
    assert not st._is_missing(RuntimeError("x"))
    error = RuntimeError("x")
    error.response = {"Error": {"Code": "NoSuchKey"}}  # type: ignore[attr-defined]
    assert st._is_missing(error)


@pytest.mark.asyncio
async def test_delete_job_objects_pages_and_is_idempotent() -> None:
    other = uuid4()
    objects = {st.job_prefix(ORG, JOB) + f"part-{i}": b"x" for i in range(5)}
    objects[st.archive_object_key(ORG, other)] = b"keep"
    client = FakeClient(objects, page=2)
    assert await st.delete_job_objects(client, ORG, JOB) == 5
    assert list(client.objects) == [st.archive_object_key(ORG, other)]
    assert await st.delete_job_objects(client, ORG, JOB) == 0


# -------------------------------------------------------------------- retention


async def _job(
    session: AsyncSession,
    organization: Organization,
    *,
    status: str = "completed",
    kind: str = "full",
    expires: datetime | None = None,
    updated: datetime | None = None,
) -> WorkspacePortabilityJob:
    job = WorkspacePortabilityJob(
        organization_id=organization.id,
        job_type="export",
        status=status,
        kind=kind,
        expires_at=expires,
    )
    session.add(job)
    await session.flush()
    job.archive_object_key = st.archive_object_key(organization.id, job.id)
    if updated is not None:
        job.updated_at = updated
    await session.commit()
    return job


async def _org(session: AsyncSession) -> Organization:
    organization = Organization(name="Jobs", slug=f"jobs-{uuid4().hex[:8]}")
    session.add(organization)
    await session.commit()
    return organization


@pytest.mark.asyncio
async def test_purge_expired_is_idempotent_and_selective(db_session: AsyncSession) -> None:
    org = await _org(db_session)
    now = datetime.now(UTC)
    past, future = now - timedelta(hours=1), now + timedelta(days=1)
    expired = await _job(db_session, org, expires=past)
    failed_upload = await _job(db_session, org, status="validation_failed", expires=past)
    fresh = await _job(db_session, org, expires=future)
    running = await _job(db_session, org, status="running", expires=past)
    legacy = await _job(db_session, org, kind="metadata_v1", expires=past)
    no_expiry = await _job(db_session, org, expires=None)
    client = FakeClient(
        {
            st.archive_object_key(org.id, expired.id): b"a",
            st.upload_object_key(org.id, failed_upload.id): b"u",
            st.archive_object_key(org.id, fresh.id): b"f",
            st.archive_object_key(org.id, running.id): b"r",
        }
    )

    first = await retention.purge_expired(db_session, client, now=now)
    await db_session.commit()
    assert first == {"expired": 2, "objects_deleted": 2, "failed": 0}
    assert set(client.objects) == {
        st.archive_object_key(org.id, fresh.id),
        st.archive_object_key(org.id, running.id),
    }
    for job in (expired, failed_upload):
        await db_session.refresh(job)
        assert job.status == "expired" and job.archive_object_key is None
    for job in (fresh, running, legacy, no_expiry):
        await db_session.refresh(job)
        assert job.status != "expired"

    second = await retention.purge_expired(db_session, client, now=now)
    assert second == {"expired": 0, "objects_deleted": 0, "failed": 0}


@pytest.mark.asyncio
async def test_purge_keeps_job_when_storage_fails(db_session: AsyncSession) -> None:
    org = await _org(db_session)
    job = await _job(db_session, org, expires=datetime.now(UTC) - timedelta(hours=1))
    client = FakeClient({st.archive_object_key(org.id, job.id): b"a"})
    client.fail_delete = True
    result = await retention.purge_expired(db_session, client)
    assert result == {"expired": 0, "objects_deleted": 0, "failed": 1}
    await db_session.refresh(job)
    assert job.status == "completed" and job.archive_object_key is not None


@pytest.mark.asyncio
async def test_purge_task_runs_with_and_without_storage(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    from contextlib import asynccontextmanager

    from app.workers import portability_tasks as tasks

    @asynccontextmanager
    async def _session() -> Any:
        yield db_session

    monkeypatch.setattr(tasks, "maintenance_session", _session)
    monkeypatch.setattr(tasks, "get_object_storage_client", lambda: None)
    assert (await tasks._purge_async())["skipped"] == 1

    org = await _org(db_session)
    job = await _job(db_session, org, expires=datetime.now(UTC) - timedelta(hours=1))
    client = FakeClient({st.archive_object_key(org.id, job.id): b"a"})
    monkeypatch.setattr(tasks, "get_object_storage_client", lambda: client)
    assert (await tasks._purge_async())["expired"] == 1


def test_purge_task_wraps_the_async_body(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.workers import portability_tasks as tasks

    seen: list[Any] = []

    def _run(coro: Any) -> dict[str, Any]:
        seen.append(coro)
        coro.close()
        return {"expired": 0}

    monkeypatch.setattr(tasks, "run_async", _run)
    assert tasks.purge_expired_archives.run() == {"expired": 0} and seen


def test_task_is_routed_and_scheduled(monkeypatch: pytest.MonkeyPatch) -> None:
    assert TASK_ROUTES["portability.archives.purge_expired"]["queue"] == "default"
    entry = BEAT_SCHEDULE["portability-archives-purge-expired"]
    assert entry["task"] == "portability.archives.purge_expired"
    assert entry["schedule"] == settings.portability_retention_interval_seconds


def test_portability_queue_is_declared_and_consumed_by_the_ingest_pool() -> None:
    assert settings.celery_queue_portability == "portability"
    assert "portability" in task_queue_names(settings)
    assert "portability" in default_pool_queues(settings)["ingest"]


@pytest.mark.parametrize("value", ["", "bad name", "x/y"])
def test_queue_name_validation(value: str) -> None:
    from pydantic import ValidationError

    from app.core.settings.portability import PortabilitySettings

    with pytest.raises(ValidationError):
        PortabilitySettings(celery_queue_portability=value)
    assert PortabilitySettings(celery_queue_portability=" jobs.v1 ").celery_queue_portability == (
        "jobs.v1"
    )


# -------------------------------------------------------------------- job guard


def test_advisory_key_is_stable_and_signed_64_bit() -> None:
    key = job_guard.advisory_key(ORG)
    assert key == job_guard.advisory_key(ORG) != job_guard.advisory_key(JOB)
    assert -(2**63) <= key < 2**63


@pytest.mark.asyncio
async def test_one_running_job_per_organization(db_session: AsyncSession) -> None:
    org, other = await _org(db_session), await _org(db_session)
    await job_guard.claim_job_slot(db_session, org.id)  # nothing running yet
    running = await _job(db_session, org, status="running")
    with pytest.raises(job_guard.JobAlreadyRunning) as raised:
        await job_guard.claim_job_slot(db_session, org.id)
    assert raised.value.job_id == running.id
    await job_guard.claim_job_slot(db_session, other.id)  # other organizations are free

    queued = await _job(db_session, other, status="queued")
    with pytest.raises(job_guard.JobAlreadyRunning):
        await job_guard.claim_job_slot(db_session, other.id)

    running.status = queued.status = "completed"
    await db_session.commit()
    await job_guard.claim_job_slot(db_session, org.id)
    await job_guard.claim_job_slot(db_session, other.id)


@pytest.mark.asyncio
async def test_metadata_v1_jobs_do_not_block_and_stale_jobs_expire(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    org = await _org(db_session)
    await _job(db_session, org, status="running", kind="metadata_v1")
    await job_guard.claim_job_slot(db_session, org.id)
    await _job(db_session, org, status="running")
    monkeypatch.setattr(settings, "portability_job_stale_seconds", 300)
    later = datetime.now(UTC) + timedelta(seconds=301)
    assert await job_guard.find_active_job(db_session, org.id) is not None
    assert await job_guard.find_active_job(db_session, org.id, now=later) is None


@pytest.mark.asyncio
async def test_global_concurrency_cap(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    org = await _org(db_session)
    monkeypatch.setattr(settings, "portability_max_concurrent_jobs", 1)
    assert await job_guard.count_running_jobs(db_session) == 0
    assert await job_guard.may_start(db_session)
    await _job(db_session, org, status="running")
    await _job(db_session, org, status="queued")
    assert await job_guard.count_running_jobs(db_session) == 1
    assert not await job_guard.may_start(db_session)


@pytest.mark.asyncio
async def test_postgres_takes_an_advisory_lock() -> None:
    from types import SimpleNamespace

    executed: list[tuple[str, dict[str, Any]]] = []

    class _Result:
        def scalar_one_or_none(self) -> None:
            return None

    class _Session:
        def get_bind(self) -> Any:
            return SimpleNamespace(dialect=SimpleNamespace(name="postgresql"))

        async def execute(self, statement: Any, params: dict[str, Any] | None = None) -> _Result:
            executed.append((str(statement), params or {}))
            return _Result()

    await job_guard.claim_job_slot(_Session(), ORG)  # type: ignore[arg-type]
    assert "pg_advisory_xact_lock" in executed[0][0]
    assert executed[0][1] == {"key": job_guard.advisory_key(ORG)}
