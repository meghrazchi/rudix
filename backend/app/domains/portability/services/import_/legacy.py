"""Detect the F186 JSON artifact (``rudix.workspace_export.v1``) in an uploaded file (R17-06).

That artifact has no encryption and no tar container: it is a UTF-8 JSON document. When an
upload is one, the validation stops with ``route = legacy_v1`` and the caller continues with the
existing F186 import path, which keeps its current limited behaviour unchanged.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Final

LEGACY_FORMAT_LABEL: Final[str] = "f186-v1"
MAX_LEGACY_BYTES: Final[int] = 64 * 1024 * 1024


def is_legacy_artifact(path: Path) -> bool:
    """True for a JSON object whose ``schema_version`` is the F186 export schema."""
    from app.domains.admin.services.portability_service import EXPORT_SCHEMA_VERSION

    try:
        if path.stat().st_size > MAX_LEGACY_BYTES:
            return False
        with path.open("rb") as handle:
            head = handle.read(64)
            if not head.lstrip().startswith(b"{"):
                return False
            handle.seek(0)
            data = json.loads(handle.read())
    except (OSError, ValueError):
        return False
    return isinstance(data, dict) and data.get("schema_version") == EXPORT_SCHEMA_VERSION
