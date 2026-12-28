"""Archive storage in the S3 bucket (1.7.0, R17-03).

Archives and uploaded import files live under ``<prefix>/<organization_id>/<job_id>/`` in the
existing private bucket; the database holds only the key. Clients never get an object URL:
``open_download`` returns an iterator plus headers for a backend-proxied response with
HTTP Range support, and the route that serves it arrives in R17-09. The client is the shared
one from ``app.clients.object_storage_client`` (passed in), never an ad-hoc client.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

from app.clients import object_storage
from app.core.config import settings

ARCHIVE_NAME = "archive.rxa"
UPLOAD_NAME = "upload.rxa"
_RANGE_RE = re.compile(r"^bytes=(\d*)-(\d*)$")


class RangeNotSatisfiable(Exception):
    """A syntactically valid Range that lies outside the object (HTTP 416)."""

    def __init__(self, size: int) -> None:
        super().__init__("range not satisfiable")
        self.size = size


class ArchiveNotFound(Exception):
    """The archive object does not exist (expired and purged, or never written)."""


@dataclass(frozen=True, slots=True)
class ByteRange:
    start: int
    end: int  # inclusive

    @property
    def length(self) -> int:
        return self.end - self.start + 1


@dataclass(slots=True)
class ArchiveDownload:
    status_code: int
    headers: dict[str, str]
    chunks: AsyncIterator[bytes] = field(repr=False)


def job_prefix(organization_id: UUID, job_id: UUID) -> str:
    """``<prefix>/<org>/<job>/``; ids are typed UUIDs, so a key cannot escape its prefix."""
    return f"{settings.portability_archive_prefix}/{organization_id}/{job_id}/"


def archive_object_key(organization_id: UUID, job_id: UUID) -> str:
    return job_prefix(organization_id, job_id) + ARCHIVE_NAME


def upload_object_key(organization_id: UUID, job_id: UUID) -> str:
    return job_prefix(organization_id, job_id) + UPLOAD_NAME


def is_portability_key(key: str, organization_id: UUID) -> bool:
    """Whether ``key`` lies under this organization's portability prefix."""
    return key.startswith(f"{settings.portability_archive_prefix}/{organization_id}/")


def expiry_from(now: datetime | None = None) -> datetime:
    return (now or datetime.now(UTC)) + timedelta(days=settings.portability_archive_expiry_days)


def parse_range(header: str | None, size: int) -> ByteRange | None:
    """Parse one ``bytes=`` range against an object of ``size`` bytes.

    Returns None when the header is absent, malformed, or asks for several ranges (the
    response is then the whole object, as RFC 9110 allows). Raises ``RangeNotSatisfiable``
    when a valid range starts past the end or a suffix range is empty.
    """
    if header is None:
        return None
    match = _RANGE_RE.match(header.strip())
    if match is None:
        return None
    first, last = match.groups()
    if not first and not last:
        return None
    if not first:
        suffix = int(last)
        if suffix == 0 or size == 0:
            raise RangeNotSatisfiable(size)
        return ByteRange(max(size - suffix, 0), size - 1)
    start = int(first)
    end = int(last) if last else size - 1
    if last and end < start:
        return None
    if start >= size:
        raise RangeNotSatisfiable(size)
    return ByteRange(start, min(end, size - 1))


def download_headers(
    size: int, selected: ByteRange | None, *, filename: str = ARCHIVE_NAME
) -> dict[str, str]:
    headers = {
        "Accept-Ranges": "bytes",
        "Content-Type": "application/octet-stream",
        "Content-Disposition": f'attachment; filename="{filename}"',
        "Cache-Control": "private, no-store",
        "X-Content-Type-Options": "nosniff",
    }
    if selected is None:
        headers["Content-Length"] = str(size)
    else:
        headers["Content-Length"] = str(selected.length)
        headers["Content-Range"] = f"bytes {selected.start}-{selected.end}/{size}"
    return headers


async def _stream(stored: object_storage.StoredObject) -> AsyncIterator[bytes]:
    try:
        async for chunk in stored.iter_chunks(settings.portability_download_chunk_bytes):
            yield chunk
    finally:
        await stored.close()


async def open_download(
    client: Any, key: str, range_header: str | None, *, bucket: str | None = None
) -> ArchiveDownload:
    """Open ``key`` for a proxied download: 200 for the whole object, 206 for one range.

    Raises ``ArchiveNotFound`` and ``RangeNotSatisfiable``; the caller maps them to 404 and
    416 (with ``Content-Range: bytes */<size>``).
    """
    target = bucket or settings.object_storage_bucket
    try:
        head = await object_storage.head_object(client, Bucket=target, Key=key)
    except Exception as exc:
        if _is_missing(exc):
            raise ArchiveNotFound from exc
        raise
    size = int(head["ContentLength"])
    selected = parse_range(range_header, size)
    kwargs: dict[str, Any] = {"Bucket": target, "Key": key}
    if selected is not None:
        kwargs["Range"] = f"bytes={selected.start}-{selected.end}"
    try:
        stored = await object_storage.get_object(client, **kwargs)
    except Exception as exc:
        # The object can be purged between the HEAD and the GET.
        if _is_missing(exc):
            raise ArchiveNotFound from exc
        raise
    return ArchiveDownload(
        status_code=200 if selected is None else 206,
        headers=download_headers(size, selected),
        chunks=_stream(stored),
    )


def _is_missing(exc: Exception) -> bool:
    response = getattr(exc, "response", None)
    code = ""
    if isinstance(response, dict):
        code = str(response.get("Error", {}).get("Code", ""))
    return code in {"404", "NoSuchKey", "NotFound"}


async def delete_job_objects(client: Any, organization_id: UUID, job_id: UUID) -> int:
    """Delete every object under the job prefix (archive, upload, parts). Idempotent."""
    prefix = job_prefix(organization_id, job_id)
    deleted = 0
    token: str | None = None
    while True:
        kwargs: dict[str, Any] = {"Bucket": settings.object_storage_bucket, "Prefix": prefix}
        if token:
            kwargs["ContinuationToken"] = token
        listing = await _list_objects(client, **kwargs)
        for item in listing.get("Contents", []):
            await object_storage.delete_object(
                client, Bucket=settings.object_storage_bucket, Key=item["Key"]
            )
            deleted += 1
        token = listing.get("NextContinuationToken") if listing.get("IsTruncated") else None
        if not token:
            return deleted


async def _list_objects(client: Any, **kwargs: Any) -> dict[str, Any]:
    result: dict[str, Any] = await asyncio.to_thread(client.list_objects_v2, **kwargs)
    return result
