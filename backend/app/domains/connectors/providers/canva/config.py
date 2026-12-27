"""The chosen folders and limits of a connection, validated before they reach an address."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

from app.domains.connectors.sdk.content_hash import hash_dict
from app.domains.connectors.services.provider_adapter import ConnectorContentError

# Canva's alias for the top level of a person's projects.
ROOT = "root"
MAX_FOLDERS = 100
DEFAULT_MAX_MB = 25
MAX_MB = 50
ID_PATTERN = r"[A-Za-z0-9_-]{1,50}"
_ID = re.compile(ID_PATTERN)
_FOLDER_PATH = re.compile(rf"/folder/({ID_PATTERN})/?")


def is_canva_id(value: object) -> bool:
    return isinstance(value, str) and _ID.fullmatch(value) is not None


def folder_of_link(text: str) -> str | None:
    """The folder id in the address of a folder page. The address itself is never opened."""
    try:
        parts = urlsplit(text.strip())
    except ValueError:
        return None
    if parts.scheme != "https" or parts.netloc.lower() not in ("www.canva.com", "canva.com"):
        return None
    match = _FOLDER_PATH.fullmatch(parts.path)
    return match.group(1) if match else None


def parse_folder(value: object) -> str:
    text = str(value).strip()
    if is_canva_id(text):
        return text
    if found := folder_of_link(text):
        return found
    raise ConnectorContentError("A chosen Canva folder is not valid. Choose it again.")


@dataclass(frozen=True)
class CanvaConfig:
    folders: tuple[str, ...]
    max_bytes: int

    def fingerprint(self) -> str:
        return hash_dict([list(self.folders), self.max_bytes])


def max_bytes(credential: dict[str, Any]) -> int:
    size = credential.get("max_file_size_mb", DEFAULT_MAX_MB)
    if not isinstance(size, int) or isinstance(size, bool) or not 1 <= size <= MAX_MB:
        raise ConnectorContentError(
            f"The largest Canva file size must be a whole number from 1 to {MAX_MB}."
        )
    return size * 1024 * 1024


def parse_config(credential: dict[str, Any], provider_source_id: str | None) -> CanvaConfig:
    """``provider_source_id`` (a job bound to one source) wins over the chosen list."""
    raw = [provider_source_id] if provider_source_id else credential.get("folder_ids") or []
    if not isinstance(raw, list):
        raise ConnectorContentError("The Canva folders must be a list.")
    folders = tuple(sorted({parse_folder(value) for value in raw}))
    # An empty list must never mean "everything".
    if not folders:
        raise ConnectorContentError("Choose at least one Canva folder.")
    if len(folders) > MAX_FOLDERS:
        raise ConnectorContentError(f"Choose at most {MAX_FOLDERS} Canva folders.")
    return CanvaConfig(folders, max_bytes(credential))
