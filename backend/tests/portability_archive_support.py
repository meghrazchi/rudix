"""Helpers to build good and hostile organization archives for the R17-02 tests."""

from __future__ import annotations

import gzip
import io
import json
from collections.abc import Iterable
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from app.domains.portability.archive import (
    ArchiveLimits,
    ArchiveWriter,
    FileEntry,
    Manifest,
    ManifestMeta,
    Report,
    file_list_checksum,
)
from app.domains.portability.archive.crypto import EncryptingSink, new_cipher
from app.domains.portability.archive.tarfmt import BLOCK, build_header, padding

PASSPHRASE = "correct horse battery staple"
ORG_ID = UUID("11111111-1111-1111-1111-111111111111")
NOW = datetime(2026, 12, 15, 10, 0, tzinfo=UTC)
CHUNK = 1024


def fast_limits(**overrides: int) -> ArchiveLimits:
    """Defaults with a cheap scrypt so tests stay fast."""
    return replace(ArchiveLimits.defaults(), scrypt_n=1024, **overrides)


def make_meta(**overrides: Any) -> ManifestMeta:
    values: dict[str, Any] = {
        "source_app_version": "1.7.0",
        "alembic_head": "20261204_0002",
        "source_instance_id": "instance-a",
        "source_organization_id": ORG_ID,
        "exported_at": NOW,
        "snapshot_at": NOW,
    }
    values.update(overrides)
    return ManifestMeta(**values)


def build_archive(
    limits: ArchiveLimits | None = None,
    *,
    tables: dict[str, list[dict[str, Any]]] | None = None,
    objects: Iterable[bytes] = (),
    vectors: dict[str, list[dict[str, Any]]] | None = None,
    graph: bool = True,
    chunk_size: int = CHUNK,
) -> bytes:
    """A complete valid archive as bytes (small chunks so tests span several)."""
    limits = limits or fast_limits()
    sink = io.BytesIO()
    with ArchiveWriter(sink, PASSPHRASE, limits, chunk_size=chunk_size) as writer:
        for name, rows in (tables or {"documents": [{"id": "a", "n": 1}]}).items():
            writer.add_table(name, rows, alembic_revision="rev1")
        for blob in objects:
            writer.add_object([blob])
        for generation, rows in (vectors or {}).items():
            writer.add_vectors(generation, rows)
        if graph:
            writer.add_graph_nodes([{"id": "n1"}])
            writer.add_graph_relationships([{"id": "r1"}])
        writer.finish(make_meta(), Report())
    return sink.getvalue()


def tar_bytes(members: Iterable[tuple[str, bytes]], *, end: bool = True) -> bytes:
    out = bytearray()
    for name, data in members:
        out += build_header(name, len(data)) + data + b"\x00" * padding(len(data))
    if end:
        out += b"\x00" * (2 * BLOCK)
    return bytes(out)


def seal(tar: bytes, limits: ArchiveLimits | None = None, *, compress: bool = True) -> bytes:
    """Compress and encrypt arbitrary tar bytes with the real stream format."""
    limits = limits or fast_limits()
    payload = gzip.compress(tar, mtime=0) if compress else tar
    sink = io.BytesIO()
    enc = EncryptingSink(sink, new_cipher(PASSPHRASE, limits, codec="gzip", chunk_size=CHUNK))
    enc.write(payload)
    enc.finish()
    return sink.getvalue()


def file_entry(path: str, data: bytes, kind: str, rows: int | None = None) -> FileEntry:
    import hashlib

    return FileEntry(
        path=path,
        kind=kind,  # type: ignore[arg-type]
        sha256=hashlib.sha256(data).hexdigest(),
        size=len(data),
        rows=rows,
    )


def manifest_bytes(files: list[FileEntry], **overrides: Any) -> bytes:
    meta = make_meta()
    payload = Manifest(
        **dict(meta), files=files, file_list_sha256=file_list_checksum(files)
    ).model_dump(mode="json")
    payload.update(overrides)
    return json.dumps(payload).encode()


REPORT_BYTES = json.dumps({"excluded": [], "warnings": []}).encode()


def hostile(members: list[tuple[str, bytes]], limits: ArchiveLimits | None = None) -> bytes:
    """Seal a tar of arbitrary members with no manifest check involved."""
    return seal(tar_bytes(members), limits)


def valid_members(extra: list[tuple[str, bytes]] | None = None) -> list[tuple[str, bytes]]:
    """Report + extras + a consistent manifest as the last member."""
    body = [("report.json", REPORT_BYTES), *(extra or [])]
    files = [
        file_entry(
            name,
            data,
            "report" if name == "report.json" else "table",
            rows=None if name == "report.json" else data.count(b"\n"),
        )
        for name, data in body
    ]
    return [*body, ("manifest.json", manifest_bytes(files))]
