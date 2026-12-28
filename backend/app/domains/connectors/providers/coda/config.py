"""The connection's Coda settings, validated before they reach an address."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from app.domains.connectors.sdk.content_hash import hash_dict
from app.domains.connectors.services.provider_adapter import ConnectorPermissionError

DOC_PATTERN = "[A-Za-z0-9_-]{3,64}"
FOLDER_PATTERN = "fl-[A-Za-z0-9_-]{1,64}"
WORKSPACE_PATTERN = "ws-[A-Za-z0-9_-]{1,64}"
# Ids of pages, tables, rows, and columns.
ID_PATTERN = "[A-Za-z0-9_-]{1,128}"
SOURCE_PATTERN = f"(doc:{DOC_PATTERN}|folder:{FOLDER_PATTERN})"
PAGE_ITEM = f"page:({DOC_PATTERN}):({ID_PATTERN})"
ROW_ITEM = f"row:({DOC_PATTERN}):({ID_PATTERN}):({ID_PATTERN})"
MAX_SOURCES = 50


@dataclass(frozen=True)
class Settings:
    sources: tuple[str, ...]
    include_rows: bool
    workspace_id: str

    def fingerprint(self) -> str:
        """A position in a listing is only good for the settings it was made with."""
        return hash_dict([self.sources, self.include_rows, self.workspace_id])[:16]


def parse_settings(credential: Mapping[str, Any], *, source_id: str | None = None) -> Settings:
    """A bad value fails the run: dropping it would change what is synced without a word."""
    sources = [source_id] if source_id else credential.get("sources") or []
    if not isinstance(sources, list) or not all(
        re.fullmatch(SOURCE_PATTERN, str(source)) for source in sources
    ):
        raise ConnectorPermissionError("The chosen Coda docs and folders are not valid.")
    workspace = str(credential.get("workspace_id") or "").strip()
    if workspace and not re.fullmatch(WORKSPACE_PATTERN, workspace):
        raise ConnectorPermissionError("The Coda workspace ID starts with ws-.")
    return Settings(
        sources=tuple(sorted({str(source) for source in sources})),
        include_rows=credential.get("include_rows") is not False,
        workspace_id=workspace,
    )


def require_sources(settings: Settings) -> Settings:
    if not settings.sources:
        raise ConnectorPermissionError("Choose at least one Coda doc or folder to sync.")
    if len(settings.sources) > MAX_SOURCES:
        raise ConnectorPermissionError(f"Choose at most {MAX_SOURCES} Coda docs and folders.")
    return settings
