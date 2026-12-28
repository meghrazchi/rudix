"""The connection's Trello settings, validated before they reach an address."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from app.domains.connectors.services.provider_adapter import ConnectorPermissionError

MIME_TYPES: Mapping[str, str] = {
    "pdf": "application/pdf",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "txt": "text/plain",
    "md": "text/plain",
    "csv": "text/csv",
    "json": "application/json",
}
DEFAULT_FILE_TYPES = ("pdf", "docx", "txt", "md")
DEFAULT_MAX_MB = 10
# Trello's own largest upload.
MAX_MB = 250
MAX_BOARDS = 100
# Ids of Trello: 24 hex characters.
ID_PATTERN = "[0-9a-f]{24}"


def is_id(value: object) -> bool:
    return isinstance(value, str) and re.fullmatch(ID_PATTERN, value) is not None


@dataclass(frozen=True)
class Settings:
    board_ids: tuple[str, ...]
    include_comments: bool
    include_attachments: bool
    file_types: frozenset[str]
    max_bytes: int

    def mime_for(self, name: str) -> str | None:
        """The MIME type of an allowed file name, else None."""
        stem, dot, extension = name.rpartition(".")
        extension = extension.lower()
        return MIME_TYPES[extension] if stem and dot and extension in self.file_types else None


def parse_settings(credential: Mapping[str, Any], *, source_id: str | None = None) -> Settings:
    """A bad value fails the run: dropping it would change what is synced without a word."""
    boards = [source_id] if source_id else credential.get("board_ids") or []
    if not isinstance(boards, list) or not all(is_id(board) for board in boards):
        raise ConnectorPermissionError("The chosen Trello boards are not valid.")
    types = credential.get("file_types") or list(DEFAULT_FILE_TYPES)
    if not isinstance(types, list) or any(str(name).lower() not in MIME_TYPES for name in types):
        raise ConnectorPermissionError("The Trello file types are not valid.")
    megabytes = credential.get("max_file_size_mb") or DEFAULT_MAX_MB
    if not isinstance(megabytes, int) or not 1 <= megabytes <= MAX_MB:
        raise ConnectorPermissionError("The largest Trello file size is not valid.")
    return Settings(
        board_ids=tuple(sorted(set(boards))),
        include_comments=credential.get("include_comments") is not False,
        include_attachments=credential.get("include_attachments") is not False,
        file_types=frozenset(str(name).lower() for name in types),
        max_bytes=megabytes * 1024 * 1024,
    )


def require_boards(settings: Settings) -> Settings:
    if not settings.board_ids:
        raise ConnectorPermissionError("Choose at least one Trello board to sync.")
    if len(settings.board_ids) > MAX_BOARDS:
        raise ConnectorPermissionError(f"Choose at most {MAX_BOARDS} Trello boards.")
    return settings
