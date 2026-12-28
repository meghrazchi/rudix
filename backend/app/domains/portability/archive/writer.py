"""Streaming archive writer: tar -> gzip -> encrypted stream, into any binary sink.

Rows and objects are spooled one entry at a time (memory up to ``SPOOL_MEMORY_BYTES``, then
a temporary file) because a tar header needs the size before the data. The archive itself
is never held in memory. ``finish`` writes ``report.json`` and then ``manifest.json`` last.

Usage::

    with ArchiveWriter(sink, passphrase, limits) as writer:
        writer.add_table("documents", rows, alembic_revision="20261204_0002")
        sha = writer.add_object(chunks)          # content addressed, written once
        writer.finish(meta, report)
"""

from __future__ import annotations

import hashlib
import tempfile
from collections.abc import Iterable, Mapping
from contextlib import suppress
from types import TracebackType
from typing import IO, Any, BinaryIO, Final

from app.domains.portability.archive import paths
from app.domains.portability.archive.codec import CODEC_GZIP, open_compressor
from app.domains.portability.archive.crypto import EncryptingSink, StreamResult, new_cipher
from app.domains.portability.archive.encoding import dump_json_document, dumps_row, encode_value
from app.domains.portability.archive.errors import (
    ArchiveFormatError,
    ArchiveLimitError,
)
from app.domains.portability.archive.limits import ArchiveLimits
from app.domains.portability.archive.manifest import (
    FileEntry,
    FileKind,
    Manifest,
    ManifestMeta,
    Report,
    file_list_checksum,
)
from app.domains.portability.archive.tarfmt import BLOCK, build_header, padding
from app.ops.backup.crypto import DEFAULT_CHUNK_SIZE

SPOOL_MEMORY_BYTES: Final[int] = 8 * 1024 * 1024
_COPY_BYTES: Final[int] = 1024 * 1024


class ArchiveWriter:
    """Write one organization archive. Not thread safe; use once."""

    def __init__(
        self,
        sink: BinaryIO,
        passphrase: str,
        limits: ArchiveLimits,
        *,
        codec: str = CODEC_GZIP,
        chunk_size: int = DEFAULT_CHUNK_SIZE,
    ) -> None:
        self._limits = limits
        cipher = new_cipher(passphrase, limits, codec=codec, chunk_size=chunk_size)
        self._enc = EncryptingSink(sink, cipher)
        self._gz = open_compressor(codec, self._enc)  # type: ignore[arg-type]
        self._entries: dict[str, FileEntry] = {}
        self._objects: set[str] = set()
        self._finished = False
        self._result: StreamResult | None = None
        self._closed = False

    def __enter__(self) -> ArchiveWriter:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        # No finish() means no final chunk: the partial output can never verify.
        if not self._finished:
            with suppress(Exception):
                self._gz.close()
        self._closed = True

    @property
    def result(self) -> StreamResult:
        """Ciphertext size and SHA-256, available after ``finish``."""
        if self._result is None:
            raise ArchiveFormatError("archive is not finished", code="archive_not_finished")
        return self._result

    def _ensure_open(self) -> None:
        if self._finished or self._closed:
            raise ArchiveFormatError("archive writer is closed", code="archive_writer_closed")

    def _put(self, path: str, spool: IO[bytes], size: int) -> None:
        if size > self._limits.max_entry_bytes:
            raise ArchiveLimitError("an entry exceeds the size limit", code="archive_entry_too_big")
        if len(self._entries) + 3 > self._limits.max_entries:
            raise ArchiveLimitError("too many entries", code="archive_too_many_entries")
        self._gz.write(build_header(path, size))
        spool.seek(0)
        while block := spool.read(_COPY_BYTES):
            self._gz.write(block)
        self._gz.write(b"\x00" * padding(size))

    def _add(
        self,
        path: str,
        kind: FileKind,
        spool: IO[bytes],
        size: int,
        digest: str,
        *,
        rows: int | None = None,
        revision: str | None = None,
    ) -> FileEntry:
        self._ensure_open()
        if path in self._entries:
            raise ArchiveFormatError("duplicate archive entry", code="archive_duplicate_entry")
        self._put(path, spool, size)
        entry = FileEntry(
            path=path, kind=kind, sha256=digest, size=size, rows=rows, alembic_revision=revision
        )
        self._entries[path] = entry
        return entry

    def _add_rows(
        self,
        path: str,
        kind: FileKind,
        rows: Iterable[Mapping[str, Any]],
        revision: str | None = None,
    ) -> int:
        digest = hashlib.sha256()
        size = count = 0
        with tempfile.SpooledTemporaryFile(max_size=SPOOL_MEMORY_BYTES) as spool:
            for row in rows:
                line = dumps_row(row)
                if len(line) - 1 > self._limits.max_row_bytes:
                    raise ArchiveLimitError(
                        "a row exceeds the size limit", code="archive_row_too_large"
                    )
                spool.write(line)
                digest.update(line)
                size += len(line)
                count += 1
            self._add(path, kind, spool, size, digest.hexdigest(), rows=count, revision=revision)
        return count

    def add_table(
        self, table: str, rows: Iterable[Mapping[str, Any]], *, alembic_revision: str | None = None
    ) -> int:
        """Write ``tables/<table>.ndjson`` (rows in the order given); returns the row count."""
        return self._add_rows(paths.table_path(table), "table", rows, alembic_revision)

    def add_vectors(self, generation: str, rows: Iterable[Mapping[str, Any]]) -> int:
        return self._add_rows(paths.vectors_path(generation), "vectors", rows)

    def add_graph_nodes(self, rows: Iterable[Mapping[str, Any]]) -> int:
        return self._add_rows(paths.GRAPH_NODES_PATH, "graph_nodes", rows)

    def add_graph_relationships(self, rows: Iterable[Mapping[str, Any]]) -> int:
        return self._add_rows(paths.GRAPH_RELATIONSHIPS_PATH, "graph_relationships", rows)

    def add_object(self, chunks: Iterable[bytes]) -> str:
        """Store content once under its SHA-256 (hex, returned). Repeats are not rewritten."""
        digest = hashlib.sha256()
        size = 0
        with tempfile.SpooledTemporaryFile(max_size=SPOOL_MEMORY_BYTES) as spool:
            for chunk in chunks:
                spool.write(chunk)
                digest.update(chunk)
                size += len(chunk)
            sha = digest.hexdigest()
            if sha not in self._objects:
                self._add(paths.object_path(sha), "object", spool, size, sha)
                self._objects.add(sha)
        return sha

    def has_object(self, sha256: str) -> bool:
        return sha256 in self._objects

    def _add_json(self, path: str, kind: FileKind, payload: Mapping[str, Any]) -> None:
        data = dump_json_document(payload)
        with tempfile.SpooledTemporaryFile(max_size=SPOOL_MEMORY_BYTES) as spool:
            spool.write(data)
            self._add(path, kind, spool, len(data), hashlib.sha256(data).hexdigest())

    def finish(self, meta: ManifestMeta, report: Report) -> Manifest:
        """Write the report and then the manifest (last), seal the stream, return the manifest."""
        self._ensure_open()
        # pydantic would silently turn NaN into null; refuse it instead.
        encode_value(meta.options.filters)
        self._add_json(paths.REPORT_PATH, "report", report.model_dump(mode="json"))
        files = sorted(self._entries.values(), key=lambda entry: entry.path)
        manifest = Manifest(**dict(meta), files=files, file_list_sha256=file_list_checksum(files))
        data = dump_json_document(manifest.model_dump(mode="json"))
        self._gz.write(build_header(paths.MANIFEST_PATH, len(data)))
        self._gz.write(data + b"\x00" * padding(len(data)))
        self._gz.write(b"\x00" * (2 * BLOCK))
        self._gz.close()
        self._result = self._enc.finish()
        self._finished = True
        return manifest
