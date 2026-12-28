"""Manifest and report schemas of the organization archive (format 2.x, R17-02).

``manifest.json`` is the last tar member. It lists every other member with SHA-256, size and
row count, and carries a checksum of that list. A reader accepts any 2.x minor (unknown
manifest fields are ignored) and refuses another major version.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Iterable
from typing import Any, Final, Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from app.domains.portability.archive.errors import ArchiveFormatError, ArchiveVersionError

FORMAT_VERSION: Final[str] = "2.0"
SUPPORTED_MAJOR: Final[int] = 2
_VERSION_RE = re.compile(r"(\d{1,4})\.(\d{1,4})")

FileKind = Literal["table", "object", "vectors", "graph_nodes", "graph_relationships", "report"]
_HEX64 = r"^[0-9a-f]{64}$"


class _Model(BaseModel):
    # Forward compatible: a newer minor version may add fields.
    model_config = ConfigDict(extra="ignore", frozen=True)


class FileEntry(_Model):
    path: str = Field(min_length=1, max_length=128)
    kind: FileKind
    sha256: str = Field(pattern=_HEX64)
    size: int = Field(ge=0)
    rows: int | None = Field(default=None, ge=0)
    alembic_revision: str | None = Field(default=None, max_length=64)


class ManifestOptions(_Model):
    partial: bool = False
    include_objects: bool = True
    include_vectors: bool = True
    include_graph: bool = True
    filters: dict[str, Any] = Field(default_factory=dict)


class EmbeddingInfo(_Model):
    model: str = Field(min_length=1, max_length=255)
    vector_size: int = Field(ge=1, le=65_536)
    distance: str = Field(min_length=1, max_length=32)


class ManifestMeta(_Model):
    """Everything in the manifest except the file list (supplied by the exporter)."""

    format_version: str = Field(default=FORMAT_VERSION, pattern=r"^\d{1,4}\.\d{1,4}$")
    source_app_version: str = Field(min_length=1, max_length=64)
    alembic_head: str = Field(min_length=1, max_length=64)
    source_instance_id: str = Field(min_length=1, max_length=128)
    source_organization_id: UUID
    exported_at: AwareDatetime
    snapshot_at: AwareDatetime
    options: ManifestOptions = Field(default_factory=ManifestOptions)
    embedding: EmbeddingInfo | None = None
    features: list[str] = Field(default_factory=list, max_length=256)


class Manifest(ManifestMeta):
    files: list[FileEntry] = Field(max_length=10_000_000)
    file_list_sha256: str = Field(pattern=_HEX64)

    def file_map(self) -> dict[str, FileEntry]:
        return {entry.path: entry for entry in self.files}


class ReportExclusion(_Model):
    table: str = Field(min_length=1, max_length=128)
    column: str | None = Field(default=None, max_length=128)
    reason: str = Field(min_length=1, max_length=512)


class ReportChange(_Model):
    """A row that changed after the snapshot, so the files, vectors or graph may be newer."""

    table: str = Field(min_length=1, max_length=128)
    id: str = Field(min_length=1, max_length=64)
    change: Literal["created", "updated"]


class Report(_Model):
    """``report.json``: what was left out and why, plus warnings.

    ``changed_after_snapshot`` is an additive 2.0 field (R17-05): rows created or updated
    between the database snapshot and the end of the export (capped; ``changes_truncated``).
    """

    excluded: list[ReportExclusion] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    changed_after_snapshot: list[ReportChange] = Field(default_factory=list)
    changes_truncated: bool = False


def file_list_checksum(files: Iterable[FileEntry]) -> str:
    """SHA-256 over ``path TAB sha256 TAB size LF`` lines sorted by path."""
    digest = hashlib.sha256()
    for entry in sorted(files, key=lambda item: item.path):
        digest.update(f"{entry.path}\t{entry.sha256}\t{entry.size}\n".encode())
    return digest.hexdigest()


def check_format_version(version: str) -> tuple[int, int]:
    """Return ``(major, minor)``; refuse a major this build cannot read."""
    match = _VERSION_RE.fullmatch(version)
    if match is None:
        raise ArchiveFormatError("invalid format version", code="archive_manifest_invalid")
    major, minor = int(match.group(1)), int(match.group(2))
    if major != SUPPORTED_MAJOR:
        raise ArchiveVersionError(
            "archive format major version is not supported by this build",
        )
    return major, minor
