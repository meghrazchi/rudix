"""Expansion limits for ZIP-based uploads (DOCX) (1.0.0, C1, R10-04).

A DOCX is a ZIP archive, and python-docx inflates its parts in memory. The upload size
limit bounds the compressed bytes only, so a small archive could expand to gigabytes in the
worker (a "zip bomb"). The checks read only the central directory (declared sizes; Python's
``zipfile`` never inflates past the declared size of an entry, so the declaration bounds the
memory) and run on upload, on connector ingestion, and again before extraction:

- at most ``MAX_ENTRIES`` entries;
- the declared uncompressed total at most ``MAX_EXPANSION_RATIO`` times the archive size plus
  ``EXPANSION_SLACK_BYTES``, and never above ``MAX_TOTAL_UNCOMPRESSED_BYTES``;
- no single entry larger than ``MAX_ENTRY_RATIO_MIN_BYTES`` with a compression ratio above
  ``MAX_EXPANSION_RATIO``.

Real documents stay far below these bounds (text-heavy DOCX compresses about 5 to 15 times).
The limits are constants in this release; making them settings is tracked in docs/31.
"""

from __future__ import annotations

import zipfile
from io import BytesIO
from pathlib import Path

from prometheus_client import Counter

from app.core.metrics import registry

MAX_ENTRIES = 10_000
MAX_EXPANSION_RATIO = 200
EXPANSION_SLACK_BYTES = 16 * 1024 * 1024
MAX_TOTAL_UNCOMPRESSED_BYTES = 1024 * 1024 * 1024
MAX_ENTRY_RATIO_MIN_BYTES = 1024 * 1024

ARCHIVE_LIMIT_REJECTIONS_TOTAL = Counter(
    "rudix_upload_archive_limit_rejections_total",
    "ZIP-based files (DOCX) refused because their declared expansion exceeds the limits",
    ["reason"],
    registry=registry,
)

ARCHIVE_LIMIT_MESSAGE = "docx archive exceeds the expansion limits"


class ArchiveLimitError(ValueError):
    """The archive is malformed or would expand beyond the limits. Safe to show."""


def _reject(reason: str, message: str = ARCHIVE_LIMIT_MESSAGE) -> ArchiveLimitError:
    ARCHIVE_LIMIT_REJECTIONS_TOTAL.labels(reason=reason).inc()
    return ArchiveLimitError(message)


def check_zip_expansion(source: bytes | Path, *, reject_unreadable: bool = True) -> None:
    """Raise :class:`ArchiveLimitError` when ``source`` would expand beyond the limits.

    An unreadable archive raises too, unless ``reject_unreadable`` is false: upload and
    connector ingestion keep accepting it as before, and extraction then fails it as a
    malformed file (the same outcome as without this check).
    """
    try:
        archive_size = source.stat().st_size if isinstance(source, Path) else len(source)
        with zipfile.ZipFile(source if isinstance(source, Path) else BytesIO(source)) as archive:
            entries = archive.infolist()
    except (zipfile.BadZipFile, zipfile.LargeZipFile, OSError, ValueError) as exc:
        if not reject_unreadable:
            return
        raise _reject("malformed", "malformed docx file") from exc
    if len(entries) > MAX_ENTRIES:
        raise _reject("entries")
    total = 0
    for entry in entries:
        total += entry.file_size
        if (
            entry.file_size > MAX_ENTRY_RATIO_MIN_BYTES
            and entry.file_size > MAX_EXPANSION_RATIO * max(entry.compress_size, 1)
        ):
            raise _reject("entry_ratio")
    allowed_total = min(
        MAX_TOTAL_UNCOMPRESSED_BYTES, MAX_EXPANSION_RATIO * archive_size + EXPANSION_SLACK_BYTES
    )
    if total > allowed_total:
        raise _reject("total")
