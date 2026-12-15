"""Archive member path rules: a closed set of safe locations (R17-02)."""

from __future__ import annotations

import re
from typing import Final

from app.domains.portability.archive.errors import ArchiveUnsafeEntryError

MANIFEST_PATH: Final[str] = "manifest.json"
REPORT_PATH: Final[str] = "report.json"
GRAPH_NODES_PATH: Final[str] = "graph/nodes.ndjson"
GRAPH_RELATIONSHIPS_PATH: Final[str] = "graph/relationships.ndjson"
MAX_NAME_BYTES: Final[int] = 100

_TABLE_RE = re.compile(r"tables/([a-z][a-z0-9_]{0,62})\.ndjson")
_OBJECT_RE = re.compile(r"objects/([0-9a-f]{64})")
_VECTORS_RE = re.compile(r"vectors/([A-Za-z0-9][A-Za-z0-9_-]{0,63})\.ndjson")


def table_path(table: str) -> str:
    return _checked(f"tables/{table}.ndjson")


def object_path(sha256: str) -> str:
    return _checked(f"objects/{sha256}")


def vectors_path(generation: str) -> str:
    return _checked(f"vectors/{generation}.ndjson")


def _checked(path: str) -> str:
    classify_path(path)
    return path


def classify_path(path: str) -> tuple[str, str]:
    """Return ``(kind, key)`` for an allowed member path, else raise a safe error.

    Kinds: ``manifest``, ``report``, ``table``, ``object``, ``vectors``, ``graph_nodes``,
    ``graph_relationships``. Absolute paths, ``..``, backslashes, empty segments, and every
    location outside the closed list are refused.
    """
    segments = path.split("/")
    if (
        not path
        or path.startswith("/")
        or "\\" in path
        or any(ord(c) < 0x20 or ord(c) == 0x7F for c in path)
        or any(part in ("", ".", "..") for part in segments)
    ):
        raise ArchiveUnsafeEntryError("archive member path is not allowed", code="archive_bad_path")
    if path == MANIFEST_PATH:
        return "manifest", ""
    if path == REPORT_PATH:
        return "report", ""
    if path == GRAPH_NODES_PATH:
        return "graph_nodes", ""
    if path == GRAPH_RELATIONSHIPS_PATH:
        return "graph_relationships", ""
    for kind, pattern in (("table", _TABLE_RE), ("object", _OBJECT_RE), ("vectors", _VECTORS_RE)):
        match = pattern.fullmatch(path)
        if match:
            return kind, match.group(1)
    raise ArchiveUnsafeEntryError(
        "archive member is outside the known layout", code="archive_unknown_entry"
    )
