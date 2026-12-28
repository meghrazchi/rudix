"""The connection's monday.com settings, validated before they reach a query."""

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
DEFAULT_FILE_TYPES = ("pdf", "docx", "txt")
DEFAULT_MAX_MB = 25
MAX_MB = 100
MAX_BOARDS = 100
ID_PATTERN = "[0-9]{1,20}"


@dataclass(frozen=True)
class Settings:
    board_ids: tuple[str, ...]
    include_updates: bool
    include_docs: bool
    include_files: bool
    file_types: frozenset[str]
    max_bytes: int
    # The administrator says that nobody hides columns or items from board members.
    nothing_hidden: bool

    def mime_for(self, name: str) -> str | None:
        """The MIME type of an allowed file name, else None."""
        stem, dot, extension = name.rpartition(".")
        extension = extension.lower()
        return MIME_TYPES[extension] if stem and dot and extension in self.file_types else None


def _switch(credential: Mapping[str, Any], name: str) -> bool:
    return credential.get(name) is not False


def parse_settings(credential: Mapping[str, Any], *, source_id: str | None = None) -> Settings:
    """A bad value fails the run: dropping it would change what is synced without a word."""
    boards = [source_id] if source_id else credential.get("board_ids") or []
    if not isinstance(boards, list) or not all(
        re.fullmatch(ID_PATTERN, str(board)) for board in boards
    ):
        raise ConnectorPermissionError("The chosen monday.com boards are not valid.")
    types = credential.get("file_types") or list(DEFAULT_FILE_TYPES)
    if not isinstance(types, list) or any(str(name).lower() not in MIME_TYPES for name in types):
        raise ConnectorPermissionError("The monday.com file types are not valid.")
    megabytes = credential.get("max_file_size_mb") or DEFAULT_MAX_MB
    if not isinstance(megabytes, int) or not 1 <= megabytes <= MAX_MB:
        raise ConnectorPermissionError("The largest monday.com file size is not valid.")
    return Settings(
        board_ids=tuple(sorted({str(board) for board in boards}, key=int)),
        include_updates=_switch(credential, "include_updates"),
        include_docs=_switch(credential, "include_docs"),
        include_files=_switch(credential, "include_files"),
        file_types=frozenset(str(name).lower() for name in types),
        max_bytes=megabytes * 1024 * 1024,
        nothing_hidden=credential.get("nothing_hidden") is True,
    )


def require_boards(settings: Settings) -> Settings:
    if not settings.board_ids:
        raise ConnectorPermissionError("Choose at least one monday.com board to sync.")
    if len(settings.board_ids) > MAX_BOARDS:
        raise ConnectorPermissionError(f"Choose at most {MAX_BOARDS} monday.com boards.")
    return settings
