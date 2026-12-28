"""The connection's Azure Blob Storage settings, validated."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from typing import Any

from app.domains.connectors.providers.azure_blob_storage.sas import (
    Sas,
    is_container_name,
    parse_sas,
)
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
MAX_CONTAINERS = 50
MAX_NAME = 1024
# Control characters, and those that XML and UTF-8 cannot carry.
_UNSAFE = re.compile("[\x00-\x1f\x7f-\x9f\ud800-\udfff\ufffe\uffff]")


@dataclass(frozen=True)
class BlobConfig:
    sas: Sas
    containers: tuple[str, ...]
    # A whole folder with its last slash, or empty.
    prefix: str
    file_types: tuple[str, ...]
    max_bytes: int

    def mime_for(self, name: str) -> str | None:
        """The MIME type of an allowed file name, else None."""
        stem, dot, extension = name.rpartition(".")
        extension = extension.lower()
        if not stem.strip() or not dot or extension not in self.file_types:
            return None
        return MIME_TYPES[extension]

    def fingerprint(self) -> str:
        """Changes when the listing or the choice of files does; holds no part of the SAS."""
        material = json.dumps(
            [self.sas.host, self.containers, self.prefix, self.file_types, self.max_bytes]
        )
        return hashlib.sha256(material.encode()).hexdigest()[:16]


def parse_config(credential: dict[str, Any], *, source_id: str | None = None) -> BlobConfig:
    """``source_id`` is the one container of a schedule that has its own."""
    sas = parse_sas(credential)
    containers = (source_id,) if source_id else _chosen(credential.get("containers"))
    if any(not is_container_name(name) for name in containers):
        raise ConnectorPermissionError("The Azure container name is not valid")
    if not all(sas.opens(name) for name in containers):
        raise ConnectorPermissionError(
            "The SAS URL is for one container only; choose that container"
        )
    types = credential.get("file_types") or list(DEFAULT_FILE_TYPES)
    if not isinstance(types, list) or any(str(t).lower() not in MIME_TYPES for t in types):
        raise ConnectorPermissionError("The Azure Blob Storage file types are not valid")
    megabytes = credential.get("max_file_size_mb") or DEFAULT_MAX_MB
    if not isinstance(megabytes, int):
        raise ConnectorPermissionError("The Azure Blob Storage maximum file size is not valid")
    return BlobConfig(
        sas=sas,
        containers=containers,
        prefix=_prefix(credential.get("prefix")),
        file_types=tuple(sorted({str(t).lower() for t in types})),
        max_bytes=min(max(megabytes, 1), MAX_MB) * 1024 * 1024,
    )


def has_dot_segment(name: str) -> bool:
    """``.`` or ``..`` as a folder: clients on the way rewrite such a path to another file."""
    return any(part in (".", "..") for part in name.split("/"))


def _chosen(value: object) -> tuple[str, ...]:
    if not isinstance(value, list) or not 0 < len(value) <= MAX_CONTAINERS:
        raise ConnectorPermissionError(f"Choose 1 to {MAX_CONTAINERS} Azure containers to sync")
    # Once each, in a fixed order: the cursor counts them.
    return tuple(sorted({str(name).strip() for name in value}))


def _prefix(value: object) -> str:
    """A whole folder: without the last slash, ``hr`` would also take ``hr-private/``."""
    if value is None:
        return ""
    folder = value.strip().strip("/") if isinstance(value, str) else "."
    if len(folder) >= MAX_NAME or has_dot_segment(folder) or _UNSAFE.search(folder):
        raise ConnectorPermissionError("The Azure Blob Storage folder is not valid")
    return f"{folder}/" if folder else ""
