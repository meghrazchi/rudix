"""Stored files of the archive: documents and member avatars (R17-05).

The relational export taps the ``documents`` and ``users`` rows and collects one reference
per stored object. Each referenced object is then streamed from object storage through the
shared client, hashed and written once under ``objects/<sha256>`` (identical content is stored
a single time). The mapping the importer needs is written as the table file
``tables/portability_object_refs.ndjson``, one row per reference:

``table``, ``column``, ``row_id``, ``key`` (the source object key), ``sha256`` (null when the
object could not be stored), ``size``, ``status`` (``stored``, ``missing``, ``unreadable``,
``unsafe_key``, ``external``, ``unavailable``, ``skipped``) and ``expected_sha256`` (a checksum recorded on
the row, when present). A missing, unreadable or mismatching object is a warning in
``report.json`` (never the key or a path); with ``strict`` it fails the export.
"""

from __future__ import annotations

import re
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from typing import Any, Final
from uuid import UUID

from app.clients import object_storage
from app.core.config import settings
from app.core.logging import get_logger
from app.domains.portability.archive import ArchiveWriter
from app.domains.portability.services import archive_storage
from app.domains.portability.services.export.bridge import LoopBridge
from app.domains.portability.services.export.findings import Findings
from app.domains.portability.services.export.progress import ProgressTracker

REFS_TABLE: Final[str] = "portability_object_refs"
_HEX64 = re.compile(r"[0-9a-f]{64}")
_URL_PREFIXES: Final[tuple[str, ...]] = ("http://", "https://", "data:")
_logger = get_logger("portability.export")
# Key layouts: uploads/<org>/<user>/..., connectors/<org>/..., sample/<org>/..., avatars/<user>/...
DOCUMENT_PREFIXES: Final[tuple[str, ...]] = ("uploads", "connectors", "sample")
AVATAR_PREFIX: Final[str] = "avatars"
MAX_DETAIL_WARNINGS: Final[int] = 100
_PROBLEMS: Final[dict[str, str]] = {
    "missing": "is missing",
    "unreadable": "could not be read",
    "unsafe_key": "reference was refused",
}

# (table, key column, id column, optional checksum column)
OBJECT_COLUMNS: Final[tuple[tuple[str, str, str, str | None], ...]] = (
    ("documents", "storage_object_key", "id", "checksum"),
    ("users", "avatar_url", "id", None),
)


@dataclass(slots=True)
class ObjectRef:
    table: str
    column: str
    row_id: str
    key: str
    expected_sha256: str | None = None
    sha256: str | None = None
    size: int | None = None
    status: str = "skipped"

    def as_row(self) -> dict[str, Any]:
        return {
            "table": self.table,
            "column": self.column,
            "row_id": self.row_id,
            "key": self.key,
            "expected_sha256": self.expected_sha256,
            "sha256": self.sha256,
            "size": self.size,
            "status": self.status,
        }


@dataclass(slots=True)
class ObjectRefCollector:
    """Row taps that remember every object reference of the exported rows."""

    refs: list[ObjectRef] = field(default_factory=list)

    def taps(self) -> dict[str, Any]:
        return {
            table: self._tap(table, column, id_column, checksum)
            for table, column, id_column, checksum in OBJECT_COLUMNS
        }

    def _tap(self, table: str, column: str, id_column: str, checksum: str | None) -> Any:
        def tap(row: Mapping[str, Any]) -> None:
            key = row.get(column)
            if not key or not isinstance(key, str):
                return
            expected = row.get(checksum) if checksum else None
            self.refs.append(
                ObjectRef(
                    table=table,
                    column=column,
                    row_id=str(row[id_column]),
                    key=key,
                    expected_sha256=expected if isinstance(expected, str) else None,
                )
            )

        return tap


def _is_missing(exc: Exception) -> bool:
    response = getattr(exc, "response", None)
    code = str(response.get("Error", {}).get("Code", "")) if isinstance(response, dict) else ""
    return code in {"404", "NoSuchKey", "NotFound"}


def _allowed_prefixes(ref: ObjectRef, organization_id: UUID) -> tuple[str, ...]:
    """Where the upload, connector, sample and avatar code really put this kind of object."""
    if ref.table == "users":
        return (f"{AVATAR_PREFIX}/{ref.row_id}/",)
    return tuple(f"{base}/{organization_id}/" for base in DOCUMENT_PREFIXES)


def _unsafe(ref: ObjectRef, organization_id: UUID) -> bool:
    """Refuse traversal, the portability prefix, and keys outside this organization's prefixes.

    A database row is not trusted to name another tenant's (or an archive's) object.
    """
    key = ref.key
    return (
        key.startswith("/")
        or "\\" in key
        or ".." in key.split("/")
        or archive_storage.is_portability_key(key, organization_id)
        or not key.startswith(_allowed_prefixes(ref, organization_id))
    )


def _store(writer: ArchiveWriter, bridge: LoopBridge, client: Any, key: str) -> tuple[str, int]:
    stored = bridge.run(
        object_storage.get_object(client, Bucket=settings.object_storage_bucket, Key=key)
    )
    sizes = [0]

    def chunks() -> Iterator[bytes]:
        for chunk in bridge.iterate(stored.iter_chunks(settings.portability_download_chunk_bytes)):
            sizes[0] += len(chunk)
            yield chunk

    try:
        sha = writer.add_object(chunks())
    finally:
        bridge.run(stored.close())
    return sha, sizes[0]


def write_objects(
    writer: ArchiveWriter,
    bridge: LoopBridge,
    client: Any | None,
    refs: list[ObjectRef],
    organization_id: UUID,
    tracker: ProgressTracker,
    findings: Findings,
    *,
    include_objects: bool,
) -> None:
    """Store every referenced object; runs in the writer thread."""
    reported = 0
    done: dict[str, tuple[str, int]] = {}
    counts = {"missing": 0, "unreadable": 0, "unsafe": 0, "mismatch": 0}
    if refs and include_objects and client is None:
        findings.problem("object storage is not available; no files were exported")
    for ref in refs:
        if not include_objects:
            ref.status = "skipped"
        elif ref.key.startswith(_URL_PREFIXES):
            ref.status = "external"
        elif client is None:
            ref.status = "unavailable"
        elif _unsafe(ref, organization_id):
            ref.status = "unsafe_key"
            counts["unsafe"] += 1
        else:
            _store_ref(writer, bridge, client, ref, done, counts)
            stored = ref.status == "stored"
            bridge.run(tracker.batch(objects=int(stored), nbytes=ref.size or 0))
        if ref.status in _PROBLEMS and reported < MAX_DETAIL_WARNINGS:
            reported += 1
            findings.warnings.append(
                f"{ref.table} {ref.row_id}: stored file {_PROBLEMS[ref.status]}"
            )
    _summaries(findings, counts)


def _store_ref(
    writer: ArchiveWriter,
    bridge: LoopBridge,
    client: Any,
    ref: ObjectRef,
    done: dict[str, tuple[str, int]],
    counts: dict[str, int],
) -> None:
    try:
        if ref.key not in done:
            done[ref.key] = _store(writer, bridge, client, ref.key)
    except Exception as exc:
        missing = _is_missing(exc)
        ref.status = "missing" if missing else "unreadable"
        counts[ref.status] += 1
        _logger.warning(
            "portability.export.object_failed", table=ref.table, error_type=type(exc).__name__
        )
        return
    ref.sha256, ref.size = done[ref.key]
    ref.status = "stored"
    expected = ref.expected_sha256
    if expected and _HEX64.fullmatch(expected) and expected != ref.sha256:
        counts["mismatch"] += 1


def _summaries(findings: Findings, counts: Mapping[str, int]) -> None:
    labels = {
        "missing": "stored files were missing and are not in the archive",
        "unreadable": "stored files could not be read and are not in the archive",
        "unsafe": "object references were refused as unsafe and are not in the archive",
        "mismatch": "stored files do not match the checksum recorded on their row",
    }
    for name, label in labels.items():
        if counts[name]:
            findings.problem(f"{counts[name]} {label}")
