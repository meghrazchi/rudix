"""Settings of a Smartsheet connection, checked with one plain sentence each."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from app.domains.connectors.services.provider_adapter import ConnectorPermissionError

# The regions of Smartsheet, as the end of their host names. A closed list, never free text.
REGIONS = ("com", "eu", "au")
ID_PATTERN = r"[0-9]{1,20}"
SOURCE_PATTERN = rf"^(?:sheet|workspace):{ID_PATTERN}$"
MAX_SOURCES = 500
DEFAULT_MAX_MB = 20
MAX_MB = 100
MIME_TYPES = {
    "pdf": "application/pdf",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "txt": "text/plain",
    "md": "text/markdown",
    "csv": "text/csv",
    "json": "application/json",
}


@dataclass(frozen=True)
class Settings:
    region: str
    sheet_ids: tuple[str, ...]
    workspace_ids: tuple[str, ...]
    include_discussions: bool
    include_attachments: bool
    max_bytes: int


def region_of(credential: Mapping[str, Any]) -> str:
    region = str(credential.get("region") or "com").strip().lower()
    if region not in REGIONS:
        raise ConnectorPermissionError("The data region must be com, eu, or au.")
    return region


def parse_settings(credential: Mapping[str, Any], *, source_id: str | None = None) -> Settings:
    """``source_id`` narrows a run of one source to that source."""
    raw = [source_id] if source_id else credential.get("sources") or []
    if not isinstance(raw, list) or len(raw) > MAX_SOURCES:
        raise ConnectorPermissionError(f"Choose at most {MAX_SOURCES} sheets and workspaces.")
    sheets: list[str] = []
    workspaces: list[str] = []
    for entry in raw:
        if not isinstance(entry, str) or re.fullmatch(SOURCE_PATTERN, entry) is None:
            raise ConnectorPermissionError("A chosen sheet or workspace is not valid.")
        kind, _, number = entry.partition(":")
        (sheets if kind == "sheet" else workspaces).append(number)
    size = credential.get("max_file_size_mb", DEFAULT_MAX_MB)
    if not isinstance(size, int) or not 1 <= size <= MAX_MB:
        raise ConnectorPermissionError(f"The largest file size must be 1 to {MAX_MB} MB.")
    return Settings(
        region=region_of(credential),
        sheet_ids=tuple(sheets),
        workspace_ids=tuple(workspaces),
        include_discussions=credential.get("include_discussions", True) is not False,
        include_attachments=credential.get("include_attachments", True) is not False,
        max_bytes=size * 1024 * 1024,
    )


def require_sources(settings: Settings) -> Settings:
    if not settings.sheet_ids and not settings.workspace_ids:
        raise ConnectorPermissionError("Choose at least one sheet or workspace to sync.")
    return settings
