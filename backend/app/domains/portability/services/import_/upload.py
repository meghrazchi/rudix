"""Resumable, chunked upload of an archive to import (R17-06, service level).

The client sends consecutive chunks by byte offset. Each chunk is stored as its own object
``<job prefix>parts/<offset, 20 digits>`` in the private bucket (the boto3 client has no append,
and S3 multipart parts cannot be smaller than 5 MiB), so a chunk is retry safe and the upload
survives restarts. ``progress.upload`` on the job row holds ``received`` (the contiguous byte
count the client resumes from), ``total`` and ``complete``. ``finalize_upload`` checks the
declared size and SHA-256 over all parts; the validation task later spools the parts, in order,
into a temporary file (``spool_upload``). Nothing here ever trusts an offset beyond what was
received: an out-of-order chunk is refused with the offset that is expected.

Errors are typed, carry a stable ``code`` and fixed messages, and never include object keys.
The caller owns the transaction (commit after a call that returns).
"""

from __future__ import annotations

import asyncio
import hashlib
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, BinaryIO, Final
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.clients import object_storage
from app.core.config import settings
from app.domains.portability.services import archive_storage, job_guard
from app.models.portability import WorkspacePortabilityJob

PARTS_DIR: Final[str] = "parts/"
STAGE_UPLOAD: Final[str] = "upload"


class UploadError(Exception):
    code = "upload_error"

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class UploadNotFound(UploadError):
    code = "upload_not_found"


class UploadClosed(UploadError):
    code = "upload_closed"


class UploadTooLarge(UploadError):
    code = "upload_too_large"


class UploadChunkInvalid(UploadError):
    code = "upload_chunk_invalid"


class UploadOffsetMismatch(UploadError):
    """The chunk does not start where the upload stands; ``expected`` is the offset to send."""

    code = "upload_offset_mismatch"

    def __init__(self, expected: int) -> None:
        super().__init__("The chunk does not continue the upload.")
        self.expected = expected


class UploadIncomplete(UploadError):
    code = "upload_incomplete"

    def __init__(self, received: int) -> None:
        super().__init__("The upload has not received all bytes yet.")
        self.received = received


class UploadChecksumMismatch(UploadError):
    code = "upload_checksum_mismatch"


class UploadStorageError(UploadError):
    code = "upload_storage_failed"


@dataclass(frozen=True, slots=True)
class UploadStatus:
    job_id: UUID
    received: int
    total: int | None
    complete: bool
    sha256: str | None


def part_key(organization_id: UUID, job_id: UUID, offset: int) -> str:
    return f"{archive_storage.job_prefix(organization_id, job_id)}{PARTS_DIR}{offset:020d}"


def _status(job: WorkspacePortabilityJob) -> UploadStatus:
    state = dict((job.progress_json or {}).get("upload") or {})
    return UploadStatus(
        job_id=job.id,
        received=int(state.get("received", 0)),
        total=state.get("total"),
        complete=bool(state.get("complete", False)),
        sha256=job.archive_sha256,
    )


def _store(job: WorkspacePortabilityJob, **changes: Any) -> None:
    progress = dict(job.progress_json or {})
    state = dict(progress.get("upload") or {})
    state.update(changes)
    progress["upload"] = state
    job.progress_json = progress  # reassigned, so the JSON change is tracked
    job.updated_at = datetime.now(UTC)


async def create_import_job(
    session: AsyncSession,
    *,
    organization_id: UUID,
    user_id: UUID | None,
    total_size: int | None = None,
) -> WorkspacePortabilityJob:
    """Claim the job slot and add an import job at stage ``upload`` (no target organization).

    ``organization_id`` is the organization the request acts for; the imported organization
    is created later by the apply step. ``total_size`` is required (the keyword stays optional
    for compatibility); an organization has at most one open upload, so an abandoned one
    (stale, not blocking) is closed here and purged by retention. Raises ``JobAlreadyRunning``,
    ``UploadChunkInvalid`` and ``UploadTooLarge``.
    """
    if total_size is None:
        raise UploadChunkInvalid("The size of the archive must be declared.")
    if total_size <= 0 or total_size > _max_upload():
        raise UploadTooLarge("The archive is larger than this instance accepts.")
    if -(-total_size // settings.portability_upload_max_chunk_bytes) > _max_parts():
        raise UploadTooLarge("The archive needs more parts than this instance accepts.")
    await job_guard.claim_job_slot(session, organization_id)
    await _close_open_uploads(session, organization_id)
    job = WorkspacePortabilityJob(
        organization_id=organization_id,
        created_by_user_id=user_id,
        job_type="import",
        kind=job_guard.FULL_KIND,
        status="queued",
        stage=STAGE_UPLOAD,
        requested_sections_json=[],
        parameters_json={},
        progress_json={"upload": {"received": 0, "total": total_size, "complete": False}},
        expires_at=archive_storage.expiry_from(),
    )
    session.add(job)
    await session.flush()
    return job


def _max_upload() -> int:
    return int(settings.portability_max_upload_bytes)


def _max_parts() -> int:
    return int(settings.portability_upload_max_parts)


async def _close_open_uploads(session: AsyncSession, organization_id: UUID) -> None:
    """Close earlier uploads of the organization that never reached validation.

    Only stale ones are left at this point (a fresh one made ``claim_job_slot`` refuse). Each
    is marked failed with an immediate expiry, so retention deletes its parts.
    """
    open_jobs = (
        (
            await session.execute(
                select(WorkspacePortabilityJob)
                .where(
                    WorkspacePortabilityJob.organization_id == organization_id,
                    WorkspacePortabilityJob.job_type == "import",
                    WorkspacePortabilityJob.kind == job_guard.FULL_KIND,
                    WorkspacePortabilityJob.status == "queued",
                    WorkspacePortabilityJob.stage == STAGE_UPLOAD,
                )
                .with_for_update()
            )
        )
        .scalars()
        .all()
    )
    now = datetime.now(UTC)
    for old in open_jobs:
        old.status = "failed"
        old.stage = "cancelled"
        old.error_message = "The upload was replaced by a newer one."
        old.expires_at = now
        old.updated_at = now


async def _load(
    session: AsyncSession, organization_id: UUID, job_id: UUID
) -> WorkspacePortabilityJob:
    job = (
        await session.execute(
            select(WorkspacePortabilityJob)
            .where(
                WorkspacePortabilityJob.id == job_id,
                WorkspacePortabilityJob.organization_id == organization_id,
                WorkspacePortabilityJob.job_type == "import",
                WorkspacePortabilityJob.kind == job_guard.FULL_KIND,
            )
            .with_for_update()
        )
    ).scalar_one_or_none()
    if job is None:
        raise UploadNotFound("The import was not found.")
    return job


def _open_job(job: WorkspacePortabilityJob) -> UploadStatus:
    if job.stage != STAGE_UPLOAD or job.status != "queued":
        raise UploadClosed("The upload is closed.")
    return _status(job)


async def get_status(session: AsyncSession, organization_id: UUID, job_id: UUID) -> UploadStatus:
    """What a client needs to resume: bytes received so far and whether it is complete."""
    return _status(await _load(session, organization_id, job_id))


async def append_chunk(
    session: AsyncSession,
    client: Any,
    *,
    organization_id: UUID,
    job_id: UUID,
    offset: int,
    data: bytes,
) -> UploadStatus:
    job = await _load(session, organization_id, job_id)
    status = _open_job(job)
    if status.complete:
        raise UploadClosed("The upload is closed.")
    if not data or len(data) > settings.portability_upload_max_chunk_bytes or offset < 0:
        raise UploadChunkInvalid("The chunk is empty or larger than the allowed chunk size.")
    if offset < status.received:
        return await _retry(client, organization_id, job_id, offset, len(data), status)
    if offset != status.received:
        raise UploadOffsetMismatch(status.received)
    limit = _max_upload() if status.total is None else min(_max_upload(), status.total)
    if offset + len(data) > limit:
        raise UploadTooLarge("The upload is larger than declared or allowed.")
    last = status.total is not None and offset + len(data) == status.total
    smallest = min(
        settings.portability_upload_min_part_bytes, settings.portability_upload_max_chunk_bytes
    )
    if len(data) < smallest and not last:
        raise UploadChunkInvalid("The chunk is smaller than the minimum part size.")
    parts = int((job.progress_json or {}).get("upload", {}).get("parts", 0))
    if parts >= _max_parts():
        raise UploadTooLarge("The upload has more parts than allowed.")
    await _put(client, part_key(organization_id, job_id, offset), data)
    _store(job, received=offset + len(data), parts=parts + 1)
    await session.flush()
    return _status(job)


async def _retry(
    client: Any, organization_id: UUID, job_id: UUID, offset: int, size: int, status: UploadStatus
) -> UploadStatus:
    """A chunk already stored (a retry after a lost response) is accepted once, unchanged."""
    try:
        head = await object_storage.head_object(
            client,
            Bucket=settings.object_storage_bucket,
            Key=part_key(organization_id, job_id, offset),
        )
        stored = int(head["ContentLength"])
    except Exception:
        stored = -1
    if stored != size:
        raise UploadOffsetMismatch(status.received)
    return status


async def _put(client: Any, key: str, data: bytes) -> None:
    if client is None:
        raise UploadStorageError("Object storage is not available.")
    try:
        await object_storage.put_object(
            client, Bucket=settings.object_storage_bucket, Key=key, Body=data
        )
    except Exception as exc:
        raise UploadStorageError("The chunk could not be stored.") from exc


async def _list_parts(client: Any, organization_id: UUID, job_id: UUID) -> list[tuple[str, int]]:
    prefix = archive_storage.job_prefix(organization_id, job_id) + PARTS_DIR
    parts: list[tuple[str, int]] = []
    token: str | None = None
    while True:
        kwargs: dict[str, Any] = {"Bucket": settings.object_storage_bucket, "Prefix": prefix}
        if token:
            kwargs["ContinuationToken"] = token
        listing = await asyncio.to_thread(client.list_objects_v2, **kwargs)
        parts.extend((item["Key"], int(item["Size"])) for item in listing.get("Contents", []))
        token = listing.get("NextContinuationToken") if listing.get("IsTruncated") else None
        if not token:
            return sorted(parts)


async def _iter_parts(client: Any, organization_id: UUID, job_id: UUID, expected: int) -> Any:
    """Yield the bytes of all parts in order; refuse gaps and a wrong total."""
    position = 0
    for key, size in await _list_parts(client, organization_id, job_id):
        if int(key.rsplit("/", 1)[-1]) != position:
            raise UploadIncomplete(position)
        stored = await object_storage.get_object(
            client, Bucket=settings.object_storage_bucket, Key=key
        )
        try:
            async for chunk in stored.iter_chunks(1024 * 1024):
                yield chunk
        finally:
            await stored.close()
        position += size
    if position != expected:
        raise UploadIncomplete(position)


async def finalize_upload(
    session: AsyncSession,
    client: Any,
    *,
    organization_id: UUID,
    job_id: UUID,
    total_size: int,
    sha256: str,
) -> UploadStatus:
    """Close the upload when ``total_size`` and ``sha256`` match what was received."""
    job = await _load(session, organization_id, job_id)
    status = _open_job(job)
    if status.total is not None and status.total != total_size:
        raise UploadChunkInvalid("The size differs from the declared size.")
    if status.received != total_size:
        raise UploadIncomplete(status.received)
    digest = hashlib.sha256()
    try:
        async for chunk in _iter_parts(client, organization_id, job_id, total_size):
            digest.update(chunk)
    except UploadIncomplete:
        _store(job, received=0, complete=False)
        await archive_storage.delete_job_objects(client, organization_id, job_id)
        await session.flush()
        raise
    if digest.hexdigest() != sha256.lower():
        _store(job, received=0, complete=False)
        await archive_storage.delete_job_objects(client, organization_id, job_id)
        await session.flush()
        raise UploadChecksumMismatch("The uploaded bytes do not match the checksum.")
    job.archive_sha256 = digest.hexdigest()
    _store(job, total=total_size, complete=True)
    await session.flush()
    return _status(job)


async def spool_upload(
    client: Any, organization_id: UUID, job_id: UUID, sink: BinaryIO, expected: int
) -> str:
    """Write the finished upload to ``sink`` (a temporary file); returns its SHA-256."""
    digest = hashlib.sha256()
    async for chunk in _iter_parts(client, organization_id, job_id, expected):
        await asyncio.to_thread(sink.write, chunk)
        digest.update(chunk)
    await asyncio.to_thread(sink.flush)
    return digest.hexdigest()
