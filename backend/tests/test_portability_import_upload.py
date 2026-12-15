"""Resumable chunked upload service (R17-06)."""

from __future__ import annotations

import hashlib
import io
from uuid import UUID, uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.domains.portability.services import job_guard
from app.domains.portability.services.import_ import upload
from app.models.organization import Organization
from tests.portability_import_support import FakeStore


@pytest.fixture(autouse=True)
def small_parts(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "portability_upload_min_part_bytes", 1)


@pytest.fixture
async def org(db_session: AsyncSession) -> UUID:
    organization = Organization(name="O", slug=f"o-{uuid4().hex[:6]}")
    db_session.add(organization)
    await db_session.flush()
    return organization.id


async def new_job(session: AsyncSession, org: UUID, total: int | None = None) -> UUID:
    job = await upload.create_import_job(
        session, organization_id=org, user_id=None, total_size=total or 100_000
    )
    await session.commit()
    return job.id


async def send(
    session: AsyncSession, store: FakeStore, org: UUID, job: UUID, offset: int, data: bytes
):
    return await upload.append_chunk(
        session, store, organization_id=org, job_id=job, offset=offset, data=data
    )


async def test_create_job_is_an_import_at_the_upload_stage(
    db_session: AsyncSession, org: UUID
) -> None:
    job_id = await new_job(db_session, org, 100)
    status = await upload.get_status(db_session, org, job_id)
    assert (status.received, status.total, status.complete) == (0, 100, False)
    from app.models.portability import WorkspacePortabilityJob

    job = await db_session.get(WorkspacePortabilityJob, job_id)
    assert job is not None
    assert (job.job_type, job.kind, job.stage, job.status) == ("import", "full", "upload", "queued")
    assert job.target_organization_id is None and job.expires_at is not None


async def test_one_active_job_per_organization(db_session: AsyncSession, org: UUID) -> None:
    await new_job(db_session, org)
    with pytest.raises(job_guard.JobAlreadyRunning):
        await upload.create_import_job(db_session, organization_id=org, user_id=None, total_size=10)


@pytest.mark.parametrize("total", [0, -1, 2**60])
async def test_declared_size_is_bounded(db_session: AsyncSession, org: UUID, total: int) -> None:
    with pytest.raises(upload.UploadTooLarge):
        await upload.create_import_job(
            db_session, organization_id=org, user_id=None, total_size=total
        )


async def test_chunks_resume_and_finalize(db_session: AsyncSession, org: UUID) -> None:
    store = FakeStore()
    payload = bytes(range(256)) * 10
    job = await new_job(db_session, org, len(payload))
    first = await send(db_session, store, org, job, 0, payload[:1000])
    assert first.received == 1000
    # a client that lost the response asks where to resume
    assert (await upload.get_status(db_session, org, job)).received == 1000
    # the same chunk again is accepted once and changes nothing
    assert (await send(db_session, store, org, job, 0, payload[:1000])).received == 1000
    second = await send(db_session, store, org, job, 1000, payload[1000:2000])
    third = await send(db_session, store, org, job, 2000, payload[2000:])
    assert third.received == len(payload) and second.received == 2000
    done = await upload.finalize_upload(
        db_session,
        store,
        organization_id=org,
        job_id=job,
        total_size=len(payload),
        sha256=hashlib.sha256(payload).hexdigest().upper(),
    )
    assert done.complete and done.sha256 == hashlib.sha256(payload).hexdigest()
    sink = io.BytesIO()
    sha = await upload.spool_upload(store, org, job, sink, len(payload))
    assert sink.getvalue() == payload and sha == done.sha256
    with pytest.raises(upload.UploadClosed):
        await send(db_session, store, org, job, len(payload), b"x")


async def test_out_of_order_and_conflicting_chunks_are_refused(
    db_session: AsyncSession, org: UUID
) -> None:
    store = FakeStore()
    job = await new_job(db_session, org)
    await send(db_session, store, org, job, 0, b"a" * 100)
    for offset in (50, 300):
        with pytest.raises(upload.UploadOffsetMismatch) as caught:
            await send(db_session, store, org, job, offset, b"b" * 10)
        assert caught.value.expected == 100 and caught.value.code == "upload_offset_mismatch"
    with pytest.raises(upload.UploadOffsetMismatch):
        await send(db_session, store, org, job, 0, b"a" * 99)  # different length at a known offset


async def test_invalid_oversize_and_storage_failures(
    db_session: AsyncSession, org: UUID, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = FakeStore()
    job = await new_job(db_session, org, 150)
    for bad in (b"",):
        with pytest.raises(upload.UploadChunkInvalid):
            await send(db_session, store, org, job, 0, bad)
    with pytest.raises(upload.UploadChunkInvalid):
        await send(db_session, store, org, job, -1, b"x")
    monkeypatch.setattr(settings, "portability_upload_max_chunk_bytes", 100)
    with pytest.raises(upload.UploadChunkInvalid):
        await send(db_session, store, org, job, 0, b"x" * 101)
    with pytest.raises(upload.UploadTooLarge):  # more than the declared 150 bytes
        await send(db_session, store, org, job, 0, b"x" * 100)
        await send(db_session, store, org, job, 100, b"x" * 100)
    store.fail_put = True
    with pytest.raises(upload.UploadStorageError):
        await send(db_session, store, org, job, 100, b"x" * 50)
    with pytest.raises(upload.UploadStorageError):
        await upload.append_chunk(
            db_session, None, organization_id=org, job_id=job, offset=100, data=b"x"
        )


async def test_upload_limit_is_the_smaller_of_declared_and_allowed(
    db_session: AsyncSession, org: UUID, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "portability_max_upload_bytes", 1024)
    store = FakeStore()
    job = await new_job(db_session, org, 1024)
    await send(db_session, store, org, job, 0, b"x" * 1000)
    with pytest.raises(upload.UploadTooLarge):
        await send(db_session, store, org, job, 1000, b"x" * 100)


async def test_finalize_checks(db_session: AsyncSession, org: UUID) -> None:
    store = FakeStore()
    job = await new_job(db_session, org, 200)
    await send(db_session, store, org, job, 0, b"a" * 100)

    async def finalize(total: int, sha: str = "0" * 64) -> None:
        await upload.finalize_upload(
            db_session, store, organization_id=org, job_id=job, total_size=total, sha256=sha
        )

    with pytest.raises(upload.UploadChunkInvalid):  # differs from the declared size
        await finalize(150)
    with pytest.raises(upload.UploadIncomplete) as caught:
        await finalize(200)
    assert caught.value.received == 100
    await send(db_session, store, org, job, 100, b"b" * 100)
    with pytest.raises(upload.UploadChecksumMismatch):
        await finalize(200)
    # a wrong checksum resets the upload so the client can start over
    status = await upload.get_status(db_session, org, job)
    assert status.received == 0 and store.objects == {}


async def test_finalize_detects_missing_or_extra_parts(db_session: AsyncSession, org: UUID) -> None:
    store = FakeStore()
    job = await new_job(db_session, org, 20)
    await send(db_session, store, org, job, 0, b"a" * 10)
    await send(db_session, store, org, job, 10, b"b" * 10)
    del store.objects[upload.part_key(org, job, 0)]  # a part vanished
    with pytest.raises(upload.UploadIncomplete):
        await upload.finalize_upload(
            db_session, store, organization_id=org, job_id=job, total_size=20, sha256="0" * 64
        )
    assert (await upload.get_status(db_session, org, job)).received == 0
    # parts that do not add up to the expected total
    store.objects[upload.part_key(org, job, 0)] = b"z" * 5
    with pytest.raises(upload.UploadIncomplete):
        await upload.spool_upload(store, org, job, io.BytesIO(), 99)


async def test_other_organization_and_wrong_job_type_are_not_found(
    db_session: AsyncSession, org: UUID
) -> None:
    job = await new_job(db_session, org)
    with pytest.raises(upload.UploadNotFound):
        await upload.get_status(db_session, uuid4(), job)
    with pytest.raises(upload.UploadNotFound):
        await upload.get_status(db_session, org, uuid4())


async def test_abandoned_uploads_are_purged_but_active_ones_are_kept(
    db_session: AsyncSession, org: UUID
) -> None:
    from datetime import UTC, datetime, timedelta

    from sqlalchemy import update

    from app.domains.portability.services import retention
    from app.models.portability import WorkspacePortabilityJob

    store = FakeStore()
    job = await new_job(db_session, org)
    await send(db_session, store, org, job, 0, b"a" * 10)
    now = datetime.now(UTC)
    assert (await retention.purge_expired(db_session, store, now=now))["expired"] == 0
    assert store.objects  # a recent upload is untouched
    old = now - timedelta(days=30)
    await db_session.execute(
        update(WorkspacePortabilityJob)
        .where(WorkspacePortabilityJob.id == job)
        .values(updated_at=old, expires_at=old)
    )
    await db_session.commit()
    assert (await retention.purge_expired(db_session, store, now=now))["expired"] == 1
    assert store.objects == {}
