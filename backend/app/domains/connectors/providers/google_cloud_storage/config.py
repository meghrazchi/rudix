"""The connection's Google Cloud Storage settings, validated."""

from __future__ import annotations

import hashlib
import json
import re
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
DEFAULT_FILE_TYPES = ("pdf", "docx", "txt", "md")
DEFAULT_MAX_MB = 25
MAX_MB = 100
_MAX_PREFIX_BYTES = 1024
_BUCKET = re.compile(r"[a-z0-9][a-z0-9._-]{1,220}[a-z0-9]")
_ADDRESS = re.compile(r"\d+(?:\.\d+){3}")
# An id (older ones carry a domain: "example.com:name"), or a project number.
_PROJECT = re.compile(r"(?:[a-z0-9][a-z0-9.-]{0,60}:)?[a-z][a-z0-9-]{4,28}[a-z0-9]|\d{6,20}")


@dataclass(frozen=True)
class StorageConfig:
    bucket: str
    # A plain start of the object names, as in the API: "hr" also matches "hr-old/a.pdf".
    prefix: str
    file_types: tuple[str, ...]
    max_bytes: int

    def fingerprint(self) -> str:
        material = json.dumps([self.bucket, self.prefix, self.file_types, self.max_bytes])
        return hashlib.sha256(material.encode()).hexdigest()[:16]


def is_bucket_name(value: str) -> bool:
    """The documented naming rules: such a name is always one plain path segment."""
    parts = value.split(".")
    return (
        _BUCKET.fullmatch(value) is not None
        and all(0 < len(part) <= 63 for part in parts)
        and _ADDRESS.fullmatch(value) is None
        and not value.startswith("goog")
    )


def is_project_id(value: str) -> bool:
    return _PROJECT.fullmatch(value) is not None


def mime_for(name: str, file_types: tuple[str, ...]) -> str | None:
    """The MIME type of an allowed object name, else None. A folder marker has none."""
    stem, dot, extension = name.rpartition("/")[2].rpartition(".")
    extension = extension.lower()
    return MIME_TYPES[extension] if stem and dot and extension in file_types else None


def chosen_buckets(credential: dict[str, Any]) -> list[str]:
    raw = credential.get("buckets") or []
    if not isinstance(raw, list):
        raise ConnectorPermissionError("The Google Cloud Storage bucket must be a list")
    return [str(value).strip() for value in raw]


def parse_config(credential: dict[str, Any], *, source_id: str | None = None) -> StorageConfig:
    buckets = [source_id] if source_id else chosen_buckets(credential)
    if len(buckets) != 1:
        raise ConnectorPermissionError("Choose exactly one Google Cloud Storage bucket to sync")
    if not is_bucket_name(buckets[0]):
        raise ConnectorPermissionError("The Google Cloud Storage bucket name is not valid")
    types = credential.get("file_types") or list(DEFAULT_FILE_TYPES)
    if not isinstance(types, list) or any(str(t).lower() not in MIME_TYPES for t in types):
        raise ConnectorPermissionError("The Google Cloud Storage file types are not valid")
    megabytes = credential.get("max_file_size_mb") or DEFAULT_MAX_MB
    if not isinstance(megabytes, int):
        raise ConnectorPermissionError("The Google Cloud Storage maximum file size is not valid")
    return StorageConfig(
        bucket=buckets[0],
        prefix=_prefix(credential.get("prefix") or ""),
        file_types=tuple(sorted({str(t).lower() for t in types})),
        max_bytes=min(max(megabytes, 1), MAX_MB) * 1024 * 1024,
    )


def _prefix(value: Any) -> str:
    """Refused rather than repaired: a cleaned prefix could match more than was meant."""
    if not isinstance(value, str) or re.search(r"[\r\n]", value):
        raise ConnectorPermissionError("The Google Cloud Storage folder is not valid")
    if value.startswith(("/", "gs://")):
        raise ConnectorPermissionError(
            "Write the Google Cloud Storage folder without the bucket and without a slash in front"
        )
    if len(value.encode()) > _MAX_PREFIX_BYTES:
        raise ConnectorPermissionError("The Google Cloud Storage folder is too long")
    return value
