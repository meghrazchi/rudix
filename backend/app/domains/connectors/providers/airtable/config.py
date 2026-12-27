"""The connection's Airtable settings, validated before they reach an address."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from app.domains.connectors.sdk.content_hash import hash_dict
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
MAX_BASES = 50
BASE_PATTERN = "app[A-Za-z0-9]{14}"
TABLE_PATTERN = "tbl[A-Za-z0-9]{14}"
RECORD_PATTERN = "rec[A-Za-z0-9]{14}"
FILE_PATTERN = "att[A-Za-z0-9]{14}"
GROUP_PATTERN = "ugp[A-Za-z0-9]{14}"


@dataclass(frozen=True)
class Settings:
    base_ids: tuple[str, ...]
    include_comments: bool
    include_files: bool
    file_types: frozenset[str]
    max_bytes: int

    def mime_for(self, name: str) -> str | None:
        """The MIME type of an allowed file name, else None."""
        stem, dot, extension = name.rpartition(".")
        extension = extension.lower()
        return MIME_TYPES[extension] if stem and dot and extension in self.file_types else None

    def fingerprint(self) -> str:
        """A position in a listing is only good for the settings it was made with."""
        return hash_dict([self.base_ids, self.include_comments, self.include_files])[:16]


def parse_settings(credential: Mapping[str, Any], *, source_id: str | None = None) -> Settings:
    """A bad value fails the run: dropping it would change what is synced without a word."""
    bases = [source_id] if source_id else credential.get("base_ids") or []
    if not isinstance(bases, list) or not all(
        re.fullmatch(BASE_PATTERN, str(base)) for base in bases
    ):
        raise ConnectorPermissionError("The chosen Airtable bases are not valid.")
    types = credential.get("file_types") or list(DEFAULT_FILE_TYPES)
    if not isinstance(types, list) or any(str(name).lower() not in MIME_TYPES for name in types):
        raise ConnectorPermissionError("The Airtable file types are not valid.")
    megabytes = credential.get("max_file_size_mb") or DEFAULT_MAX_MB
    if not isinstance(megabytes, int) or not 1 <= megabytes <= MAX_MB:
        raise ConnectorPermissionError("The largest Airtable file size is not valid.")
    return Settings(
        base_ids=tuple(sorted({str(base) for base in bases})),
        include_comments=credential.get("include_comments") is not False,
        include_files=credential.get("include_files") is not False,
        file_types=frozenset(str(name).lower() for name in types),
        max_bytes=megabytes * 1024 * 1024,
    )


def require_bases(settings: Settings) -> Settings:
    if not settings.base_ids:
        raise ConnectorPermissionError("Choose at least one Airtable base to sync.")
    if len(settings.base_ids) > MAX_BASES:
        raise ConnectorPermissionError(f"Choose at most {MAX_BASES} Airtable bases.")
    return settings
