"""The connection's Dropbox settings, validated."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Any

from app.domains.connectors.services.provider_adapter import ConnectorPermissionError

MIME_TYPES: dict[str, str] = {
    "pdf": "application/pdf",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "txt": "text/plain",
    "md": "text/plain",
    "csv": "text/csv",
    "json": "application/json",
}
DEFAULT_FILE_TYPES = ("pdf", "docx", "txt")
DEFAULT_MAX_MB = 25
MAX_MB = 100
MAX_FOLDERS = 50


@dataclass(frozen=True)
class DropboxConfig:
    folders: tuple[str, ...]
    file_types: tuple[str, ...]
    max_bytes: int
    include_team_spaces: bool
    # A team admin connected: the token acts for the whole team.
    team_token: bool

    def mime_for(self, name: str) -> str | None:
        """The MIME type of an allowed file name, else None."""
        stem, dot, extension = name.rpartition(".")
        extension = extension.lower()
        return MIME_TYPES[extension] if stem and dot and extension in self.file_types else None

    def fingerprint(self) -> str:
        material = json.dumps(
            [
                self.folders,
                self.file_types,
                self.max_bytes,
                self.include_team_spaces,
                self.team_token,
            ]
        )
        return hashlib.sha256(material.encode()).hexdigest()[:16]


def parse_config(credential: dict[str, Any], *, source_id: str | None = None) -> DropboxConfig:
    """Settings without the folder check; ``require_folders`` adds it for a sync."""
    raw_folders = [source_id] if source_id else credential.get("folders") or []
    if not isinstance(raw_folders, list):
        raise ConnectorPermissionError("Dropbox folders must be a list")
    types = credential.get("file_types") or list(DEFAULT_FILE_TYPES)
    if not isinstance(types, list) or any(str(t).lower() not in MIME_TYPES for t in types):
        raise ConnectorPermissionError("Dropbox file types are not valid")
    try:
        megabytes = int(credential.get("max_file_size_mb") or DEFAULT_MAX_MB)
    except (TypeError, ValueError):
        raise ConnectorPermissionError("Dropbox maximum file size is not valid") from None
    return DropboxConfig(
        folders=_folders([str(value) for value in raw_folders]),
        file_types=tuple(sorted({str(t).lower() for t in types})),
        max_bytes=min(max(megabytes, 1), MAX_MB) * 1024 * 1024,
        include_team_spaces=credential.get("include_team_spaces") is True,
        team_token="team_data.member" in (credential.get("scopes") or []),
    )


def require_folders(config: DropboxConfig) -> DropboxConfig:
    if not config.folders:
        raise ConnectorPermissionError("Choose at least one Dropbox folder to sync")
    if len(config.folders) > MAX_FOLDERS:
        raise ConnectorPermissionError("Too many Dropbox folders are configured")
    return config


def _folders(values: list[str]) -> tuple[str, ...]:
    """Normalized folder ids and paths; the whole Dropbox is never a choice."""
    cleaned: set[str] = set()
    for value in values:
        value = value.strip()
        if value.startswith("id:"):
            cleaned.add(value)
            continue
        path = value.strip("/").lower()
        if path:
            cleaned.add(f"/{path}")
    # A folder inside another chosen folder is already covered.
    return tuple(
        sorted(
            path
            for path in cleaned
            if not any(path.startswith(f"{other}/") for other in cleaned if other != path)
        )
    )
