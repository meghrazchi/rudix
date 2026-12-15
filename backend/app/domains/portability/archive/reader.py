"""Streaming, two-pass archive reader that treats its input as untrusted (R17-02).

``manifest.json`` is the LAST tar member, so nothing can be trusted until the whole stream
has been read. The reader therefore works in two passes over a SEEKABLE source (a file path
or a seekable binary file, e.g. a spooled temporary file):

1. ``verify()`` streams the full archive once: authenticated decryption (every chunk and the
   final chunk), safe tar parsing, caps on sizes, entry count, rows, and compression ratio,
   per-file SHA-256, strict JSON for every row, then the manifest: version, file list,
   file-list checksum, row counts. Nothing is yielded to a caller during this pass. Any
   problem raises a safe ``ArchiveError`` and the importer must not apply anything.
2. ``walk()`` / ``iter_*`` stream the members again for the caller (the importer). Hashes
   are re-checked against pass 1, so a source file swapped between the passes is detected.

Memory stays bounded: one encrypted chunk, one compressor window, and one NDJSON row. The
scrypt key is derived once. Pass 2 costs one decompression pass per ``iter_*`` call, so an
importer should prefer a single ``walk()`` over many ``iter_*`` calls on a big archive.
"""

from __future__ import annotations

import hashlib
import io
import zlib
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Any, BinaryIO, Final

from pydantic import ValidationError

from app.domains.portability.archive import paths
from app.domains.portability.archive.codec import open_decompressor
from app.domains.portability.archive.crypto import ArchiveCipher, DecryptingStream, open_cipher
from app.domains.portability.archive.encoding import iter_ndjson, loads_strict
from app.domains.portability.archive.errors import (
    ArchiveFormatError,
    ArchiveIntegrityError,
    ArchiveLimitError,
)
from app.domains.portability.archive.limits import ArchiveLimits
from app.domains.portability.archive.manifest import (
    Manifest,
    Report,
    check_format_version,
    file_list_checksum,
)
from app.domains.portability.archive.tarfmt import BLOCK, padding, parse_header

MAX_META_BYTES: Final[int] = 64 * 1024 * 1024
RATIO_FLOOR_BYTES: Final[int] = 1024 * 1024
# Decompressor read-ahead lag allowance for the per entry ratio window.
RATIO_SLACK_BYTES: Final[int] = 64 * 1024
_NDJSON_KINDS: Final[frozenset[str]] = frozenset(
    {"table", "vectors", "graph_nodes", "graph_relationships"}
)


class _TarSource:
    """Counting reader over the decompressed tar stream; enforces total size and ratio."""

    def __init__(self, gz: IO[bytes], dec: DecryptingStream, limits: ArchiveLimits) -> None:
        self._gz = gz
        self._dec = dec
        self._limits = limits
        self.total = 0
        self._entry_total = 0
        self._entry_out = 0

    def begin_entry(self) -> None:
        """Start a per entry ratio window (a big honest entry must not dilute a bomb)."""
        self._entry_total = self.total
        self._entry_out = self._dec.bytes_out

    def read(self, size: int) -> bytes:
        try:
            data = self._gz.read(size)
        except (OSError, EOFError, zlib.error) as exc:
            raise ArchiveFormatError(
                "archive compression is corrupt", code="archive_compression_invalid"
            ) from exc
        self.total += len(data)
        if self.total > self._limits.max_archive_bytes:
            raise ArchiveLimitError("archive is too large", code="archive_too_large")
        ratio = self._limits.max_compression_ratio
        entry_in = self._dec.bytes_out - self._entry_out + RATIO_SLACK_BYTES
        if (
            self.total > RATIO_FLOOR_BYTES and self.total > ratio * max(self._dec.bytes_out, 1)
        ) or (
            self.total - self._entry_total > RATIO_FLOOR_BYTES
            and self.total - self._entry_total > ratio * entry_in
        ):
            raise ArchiveLimitError(
                "compression ratio is too high", code="archive_compression_ratio"
            )
        return data

    def read_exact(self, size: int) -> bytes:
        parts: list[bytes] = []
        remaining = size
        while remaining:
            data = self.read(remaining)
            if not data:
                raise ArchiveIntegrityError("archive is truncated", code="archive_truncated")
            parts.append(data)
            remaining -= len(data)
        return b"".join(parts)

    def skip(self, size: int) -> None:
        while size:
            size -= len(self.read_exact(min(size, 1024 * 1024)))


class _MemberStream(io.RawIOBase):
    """Bounded, hashing view of one tar member. Never reads past its own size."""

    def __init__(self, source: _TarSource, size: int) -> None:
        super().__init__()
        self._source = source
        self.remaining = size
        self.size = size
        self._digest = hashlib.sha256()

    def readable(self) -> bool:
        return True

    def readinto(self, b: bytearray | memoryview) -> int:  # type: ignore[override]
        want = min(len(b), self.remaining)
        if want == 0:
            return 0
        data = self._source.read_exact(want)
        b[: len(data)] = data
        self.remaining -= len(data)
        self._digest.update(data)
        return len(data)

    def drain(self) -> None:
        scratch = bytearray(1024 * 1024)
        while self.readinto(scratch):
            pass

    @property
    def sha256(self) -> str:
        return self._digest.hexdigest()


@dataclass(slots=True)
class ArchiveMember:
    """One archive entry. Consume ``stream`` before advancing the iterator."""

    path: str
    kind: str
    key: str
    size: int
    stream: IO[bytes]


def _read_bounded(stream: IO[bytes]) -> bytes:
    data = stream.read(MAX_META_BYTES + 1)
    if len(data) > MAX_META_BYTES:
        raise ArchiveLimitError("metadata file is too large", code="archive_entry_too_big")
    return data


class ArchiveReader:
    """Verify then read an organization archive. See the module docstring for the contract."""

    def __init__(self, source: Path | BinaryIO, passphrase: str, limits: ArchiveLimits) -> None:
        self._source = source
        self._passphrase = passphrase
        self._limits = limits
        self._manifest: Manifest | None = None
        self._report: Report | None = None
        self._observed: dict[str, tuple[str, int]] = {}
        self._rows: dict[str, int] = {}
        self._cipher: ArchiveCipher | None = None
        self._shared_busy = False

    @property
    def manifest(self) -> Manifest:
        if self._manifest is None:
            raise ArchiveFormatError("archive is not verified", code="archive_not_verified")
        return self._manifest

    @property
    def report(self) -> Report:
        if self._report is None:
            raise ArchiveFormatError("archive is not verified", code="archive_not_verified")
        return self._report

    @contextmanager
    def _open(self) -> Iterator[BinaryIO]:
        if isinstance(self._source, Path):
            try:
                handle: BinaryIO = self._source.open("rb")
            except OSError as exc:
                raise ArchiveFormatError(
                    "archive file cannot be opened", code="archive_unreadable"
                ) from exc
            with handle:
                yield handle
        else:
            # A caller supplied handle has ONE position: a second concurrent walk would
            # seek it under the first. Refuse instead of reading interleaved garbage.
            if self._shared_busy:
                raise ArchiveFormatError(
                    "another walk is active on this source", code="archive_walk_active"
                )
            self._shared_busy = True
            try:
                self._source.seek(0)
                yield self._source
            finally:
                self._shared_busy = False

    # ----- pass machinery -------------------------------------------------------------

    def _walk(self, *, record: bool) -> Iterator[ArchiveMember]:
        with self._open() as src:
            if self._cipher is None:
                self._cipher = open_cipher(src, self._passphrase, self._limits)
                src.seek(0)
            dec = DecryptingStream(src, self._cipher)
            gz = open_decompressor(self._cipher.codec, dec)  # type: ignore[arg-type]
            tar = _TarSource(gz, dec, self._limits)
            yield from self._members(tar, record=record)
            self._finish_stream(tar)

    def _members(self, tar: _TarSource, *, record: bool) -> Iterator[ArchiveMember]:
        seen: set[str] = set()
        manifest_seen = False
        while True:
            tar.begin_entry()
            header = parse_header(tar.read_exact(BLOCK))
            if header is None:
                break
            if manifest_seen:
                raise ArchiveFormatError(
                    "entries after the manifest", code="archive_manifest_not_last"
                )
            kind, key = paths.classify_path(header.name)
            if header.name in seen:
                raise ArchiveFormatError("duplicate archive entry", code="archive_duplicate_entry")
            seen.add(header.name)
            if len(seen) > self._limits.max_entries:
                raise ArchiveLimitError("too many entries", code="archive_too_many_entries")
            if header.size > self._limits.max_entry_bytes:
                raise ArchiveLimitError(
                    "an entry exceeds the size limit", code="archive_entry_too_big"
                )
            raw = _MemberStream(tar, header.size)
            stream = io.BufferedReader(raw, buffer_size=256 * 1024)
            yield ArchiveMember(header.name, kind, key, header.size, stream)
            raw.drain()
            tar.skip(padding(header.size))
            self._check_member(header.name, raw, record=record)
            manifest_seen = kind == "manifest"
        if tar.read_exact(BLOCK).strip(b"\x00"):
            raise ArchiveFormatError("malformed tar end marker", code="archive_tar_invalid")

    def _check_member(self, path: str, raw: _MemberStream, *, record: bool) -> None:
        current = (raw.sha256, raw.size)
        if record:
            self._observed[path] = current
        elif self._observed.get(path) != current:
            raise ArchiveIntegrityError("archive changed between passes", code="archive_changed")

    @staticmethod
    def _finish_stream(tar: _TarSource) -> None:
        # Reading the compressor to its end also reads the encrypted stream to its final,
        # authenticated chunk, because the compressor only stops when its input returns EOF.
        while chunk := tar.read(1024 * 1024):
            if chunk.strip(b"\x00"):
                raise ArchiveFormatError("data after the end marker", code="archive_tar_invalid")

    # ----- pass 1 ---------------------------------------------------------------------

    def verify(self) -> Manifest:
        """Pass 1. Raises a safe ``ArchiveError`` unless the archive is complete and intact."""
        self._observed.clear()
        self._rows.clear()
        manifest_raw: bytes | None = None
        report_raw: bytes | None = None
        for member in self._walk(record=True):
            if member.kind == "manifest":
                manifest_raw = _read_bounded(member.stream)
            elif member.kind == "report":
                report_raw = _read_bounded(member.stream)
            elif member.kind in _NDJSON_KINDS:
                self._rows[member.path] = sum(
                    1 for _ in iter_ndjson(member.stream, self._limits.max_row_bytes)
                )
        if manifest_raw is None:
            raise ArchiveIntegrityError(
                "archive is incomplete: manifest missing", code="archive_manifest_missing"
            )
        manifest = self._parse_manifest(manifest_raw)
        self._check_files(manifest)
        self._report = self._parse_report(report_raw)
        self._manifest = manifest
        return manifest

    @staticmethod
    def _parse_manifest(raw: bytes) -> Manifest:
        data = loads_strict(raw)
        try:
            manifest = Manifest.model_validate(data)
        except ValidationError as exc:
            raise ArchiveFormatError(
                "manifest is malformed", code="archive_manifest_invalid"
            ) from exc
        check_format_version(manifest.format_version)
        return manifest

    @staticmethod
    def _parse_report(raw: bytes | None) -> Report:
        if raw is None:
            raise ArchiveFormatError("report is missing", code="archive_manifest_invalid")
        try:
            return Report.model_validate(loads_strict(raw))
        except ValidationError as exc:
            raise ArchiveFormatError(
                "report is malformed", code="archive_manifest_invalid"
            ) from exc

    def _check_files(self, manifest: Manifest) -> None:
        listed = manifest.file_map()
        if len(listed) != len(manifest.files):
            raise ArchiveFormatError("manifest lists a path twice", code="archive_manifest_invalid")
        observed = {p: v for p, v in self._observed.items() if p != paths.MANIFEST_PATH}
        if set(listed) != set(observed):
            raise ArchiveIntegrityError(
                "archive entries do not match the manifest", code="archive_checksum_mismatch"
            )
        for path, entry in listed.items():
            sha, size = observed[path]
            if entry.sha256 != sha or entry.size != size:
                raise ArchiveIntegrityError(
                    "archive entry checksum mismatch", code="archive_checksum_mismatch"
                )
            kind, key = paths.classify_path(path)
            if entry.kind != kind:
                raise ArchiveFormatError(
                    "manifest entry kind does not match its path", code="archive_manifest_invalid"
                )
            if kind == "object" and key != sha:
                raise ArchiveIntegrityError(
                    "object content does not match its address", code="archive_checksum_mismatch"
                )
            expected_rows = self._rows[path] if kind in _NDJSON_KINDS else None
            if entry.rows != expected_rows:
                raise ArchiveIntegrityError(
                    "archive row count mismatch", code="archive_checksum_mismatch"
                )
        if file_list_checksum(manifest.files) != manifest.file_list_sha256:
            raise ArchiveIntegrityError(
                "archive file list checksum mismatch", code="archive_checksum_mismatch"
            )

    # ----- pass 2 ---------------------------------------------------------------------

    def walk(self) -> Iterator[ArchiveMember]:
        """Pass 2 over every member except ``manifest.json`` (already parsed by ``verify``)."""
        if self._manifest is None:
            raise ArchiveFormatError("archive is not verified", code="archive_not_verified")
        for member in self._walk(record=False):
            if member.kind != "manifest":
                yield member

    def iter_rows(self, path: str) -> Iterator[dict[str, Any]]:
        """Rows of one NDJSON member (``tables/..``, ``vectors/..``, ``graph/..``)."""
        for member in self.walk():
            if member.path == path:
                yield from iter_ndjson(member.stream, self._limits.max_row_bytes)
                return

    def iter_table_rows(self, table: str) -> Iterator[dict[str, Any]]:
        return self.iter_rows(paths.table_path(table))

    def iter_vector_rows(self, generation: str) -> Iterator[dict[str, Any]]:
        return self.iter_rows(paths.vectors_path(generation))

    def iter_graph_nodes(self) -> Iterator[dict[str, Any]]:
        return self.iter_rows(paths.GRAPH_NODES_PATH)

    def iter_graph_relationships(self) -> Iterator[dict[str, Any]]:
        return self.iter_rows(paths.GRAPH_RELATIONSHIPS_PATH)

    def iter_objects(self) -> Iterator[tuple[str, IO[bytes]]]:
        """``(sha256, stream)`` per stored object; consume each stream before advancing."""
        for member in self.walk():
            if member.kind == "object":
                yield member.key, member.stream
