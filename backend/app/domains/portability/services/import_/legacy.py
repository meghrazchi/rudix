"""Detect the F186 JSON artifact (``rudix.workspace_export.v1``) in an uploaded file (R17-06).

That artifact has no encryption and no tar container: it is a UTF-8 JSON document. When an
upload is one, the validation stops with ``route = legacy_v1`` and the caller continues with the
existing F186 import path, which keeps its current limited behaviour unchanged.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Final

LEGACY_FORMAT_LABEL: Final[str] = "f186-v1"
MAX_LEGACY_BYTES: Final[int] = 64 * 1024 * 1024
_SCHEMA_KEY = re.compile(rb'"schema_version"\s*:\s*"([^"\\]{1,64})"')


def is_legacy_artifact(path: Path) -> bool:
    """True for a JSON object whose ``schema_version`` is the F186 export schema.

    The F186 download is serialized with sorted keys, so the marker is not at a fixed offset.
    The bytes are searched for the schema marker first (no parsing), so an unrelated or hostile
    file is rejected cheaply; a deeply nested document that does pass cannot crash the worker.
    """
    from app.domains.admin.services.portability_service import EXPORT_SCHEMA_VERSION

    try:
        if path.stat().st_size > MAX_LEGACY_BYTES:
            return False
        with path.open("rb") as handle:
            raw = handle.read(MAX_LEGACY_BYTES + 1)
        if not raw.lstrip().startswith(b"{"):
            return False
        marker = EXPORT_SCHEMA_VERSION.encode("ascii")
        if not any(m.group(1) == marker for m in _SCHEMA_KEY.finditer(raw)):
            return False
        data = json.loads(raw)
    except (OSError, ValueError, RecursionError, MemoryError):
        return False
    return isinstance(data, dict) and data.get("schema_version") == EXPORT_SCHEMA_VERSION
