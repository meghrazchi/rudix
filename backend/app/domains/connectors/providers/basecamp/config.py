"""The connection's Basecamp settings, checked before they reach an address."""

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
MAX_MB = 100
MAX_PROJECTS = 100
# "<account id>/<project id>", both numbers.
SOURCE_PATTERN = "[0-9]{1,15}/[0-9]{1,15}"


@dataclass(frozen=True)
class Settings:
    # Empty when no project is chosen yet.
    account: str
    projects: tuple[str, ...]
    include_messages: bool
    include_documents: bool
    include_todos: bool
    include_files: bool
    include_comments: bool
    file_types: frozenset[str]
    max_bytes: int

    def mime_for(self, name: str) -> str | None:
        """The MIME type of an allowed file name, else None."""
        stem, dot, extension = name.rpartition(".")
        extension = extension.lower()
        return MIME_TYPES[extension] if stem and dot and extension in self.file_types else None

    def fingerprint(self) -> str:
        """What a cursor belongs to: other choices start the listing again."""
        kinds = (self.include_messages, self.include_documents, self.include_todos)
        flags = "".join(str(int(flag)) for flag in (*kinds, self.include_files))
        return f"{self.account}:{','.join(self.projects)}:{flags}"


def parse_settings(credential: Mapping[str, Any], *, source_id: str | None = None) -> Settings:
    """A bad value fails the run: dropping it would change what is synced without a word."""
    chosen = [source_id] if source_id else credential.get("projects") or []
    if not isinstance(chosen, list) or not all(
        isinstance(value, str) and re.fullmatch(SOURCE_PATTERN, value) for value in chosen
    ):
        raise ConnectorPermissionError("The chosen Basecamp projects are not valid.")
    accounts = {value.split("/")[0] for value in chosen}
    if len(accounts) > 1:
        raise ConnectorPermissionError("Choose projects of one Basecamp account only.")
    if len(chosen) > MAX_PROJECTS:
        raise ConnectorPermissionError(f"Choose at most {MAX_PROJECTS} Basecamp projects.")
    types = credential.get("file_types") or list(DEFAULT_FILE_TYPES)
    if not isinstance(types, list) or any(str(name).lower() not in MIME_TYPES for name in types):
        raise ConnectorPermissionError("The Basecamp file types are not valid.")
    megabytes = credential.get("max_file_size_mb") or DEFAULT_MAX_MB
    if not isinstance(megabytes, int) or not 1 <= megabytes <= MAX_MB:
        raise ConnectorPermissionError("The largest Basecamp file size is not valid.")
    return Settings(
        account=next(iter(accounts), ""),
        projects=tuple(sorted({value.split("/")[1] for value in chosen})),
        include_messages=credential.get("include_messages") is not False,
        include_documents=credential.get("include_documents") is not False,
        include_todos=credential.get("include_todos") is not False,
        include_files=credential.get("include_files") is not False,
        include_comments=credential.get("include_comments") is not False,
        file_types=frozenset(str(name).lower() for name in types),
        max_bytes=megabytes * 1024 * 1024,
    )


def require_projects(settings: Settings) -> Settings:
    if not settings.projects:
        raise ConnectorPermissionError("Choose at least one Basecamp project to sync.")
    return settings
