"""The connection's chosen folders and file limits."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Any

from app.core.config import settings
from app.domains.connectors.sdk.content_hash import hash_dict
from app.domains.connectors.services.provider_adapter import ConnectorContentError

MIME_TYPES: dict[str, str] = {
    "pdf": "application/pdf",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "txt": "text/plain",
    "csv": "text/csv",
    "json": "application/json",
}
DEFAULT_TYPES = ("pdf", "docx", "txt", "csv")
DEFAULT_MAX_MB = 25
_ID = re.compile(r"[0-9]{1,20}")
MAX_FOLDERS = 100
# The ingestion bridge refuses anything larger.
_BRIDGE_LIMIT_MB = 100


def is_box_id(value: object) -> bool:
    return isinstance(value, str) and _ID.fullmatch(value) is not None


def _strings(value: Any) -> list[str]:
    if value is None:
        return []
    raw = value.split(",") if isinstance(value, str) else value
    if not isinstance(raw, list):
        raise ConnectorContentError("Box settings must be lists")
    return [text for item in raw if (text := str(item).strip())]


@dataclass(frozen=True)
class BoxConfig:
    folder_ids: tuple[str, ...]
    file_types: frozenset[str]
    max_bytes: int

    def extension(self, name: str) -> str | None:
        """The extension of a file of an allowed type, else None."""
        suffix = PurePosixPath(name).suffix.lower().lstrip(".")
        return suffix if suffix in self.file_types else None

    def fingerprint(self) -> str:
        return hash_dict([sorted(self.folder_ids), sorted(self.file_types), self.max_bytes])


def limits(credential: dict[str, Any]) -> tuple[frozenset[str], int]:
    """Allowed extensions and the size limit in bytes."""
    types = {item.lower().lstrip(".") for item in _strings(credential.get("file_types"))}
    if unknown := types - set(MIME_TYPES):
        raise ConnectorContentError(f"Box settings name {len(unknown)} unsupported file types")
    ceiling = min(settings.max_upload_size_mb, _BRIDGE_LIMIT_MB)
    try:
        size_mb = int(credential.get("max_file_size_mb") or DEFAULT_MAX_MB)
    except (TypeError, ValueError) as exc:
        raise ConnectorContentError("Box maximum file size is not a number") from exc
    if size_mb < 1:
        raise ConnectorContentError("Box maximum file size must be at least 1 MB")
    return frozenset(types or DEFAULT_TYPES), min(size_mb, ceiling) * 1024 * 1024


def parse_config(credential: dict[str, Any], provider_source_id: str | None) -> BoxConfig:
    """``provider_source_id`` (a job bound to one folder) wins over the configured list."""
    ids = [provider_source_id] if provider_source_id else _strings(credential.get("folder_ids"))
    ids = list(dict.fromkeys(ids))
    # An empty list must never mean "everything", and folder 0 is the whole account.
    if not ids:
        raise ConnectorContentError("Box connector needs at least one folder id")
    if len(ids) > MAX_FOLDERS or any(not is_box_id(item) or item == "0" for item in ids):
        raise ConnectorContentError("Box folder ids are not valid")
    types, max_bytes = limits(credential)
    return BoxConfig(folder_ids=tuple(ids), file_types=types, max_bytes=max_bytes)
