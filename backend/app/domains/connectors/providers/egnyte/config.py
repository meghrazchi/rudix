"""The connection's Egnyte settings, validated."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from typing import Any

from app.domains.connectors.services.provider_adapter import ConnectorPermissionError

# One lowercase DNS label: the only part of the host a customer can choose.
DOMAIN_PATTERN = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
FOLDER_ID_PATTERN = r"[A-Za-z0-9_-]{1,64}"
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
class EgnyteConfig:
    domain: str
    folders: tuple[str, ...]
    file_types: tuple[str, ...]
    max_bytes: int

    @property
    def base_url(self) -> str:
        return f"https://{self.domain}.egnyte.com"

    def mime_for(self, name: str) -> str | None:
        """The MIME type of an allowed file name, else None."""
        stem, dot, extension = name.rpartition(".")
        extension = extension.lower()
        return MIME_TYPES[extension] if stem and dot and extension in self.file_types else None

    def fingerprint(self) -> str:
        material = json.dumps([self.domain, self.folders, self.file_types, self.max_bytes])
        return hashlib.sha256(material.encode()).hexdigest()[:16]


def parse_config(credential: dict[str, Any], *, source_id: str | None = None) -> EgnyteConfig:
    """Settings without the check for chosen folders; ``require_folders`` adds it for a sync."""
    domain = credential.get("domain")
    if not isinstance(domain, str) or re.fullmatch(DOMAIN_PATTERN, domain) is None:
        raise ConnectorPermissionError("The Egnyte domain is not valid")
    folders = [source_id] if source_id else credential.get("folders") or []
    if not isinstance(folders, list) or any(
        not isinstance(folder, str) or re.fullmatch(FOLDER_ID_PATTERN, folder) is None
        for folder in folders
    ):
        raise ConnectorPermissionError("The chosen Egnyte folders are not valid")
    types = credential.get("file_types") or list(DEFAULT_FILE_TYPES)
    if not isinstance(types, list) or any(str(kind).lower() not in MIME_TYPES for kind in types):
        raise ConnectorPermissionError("The Egnyte file types are not valid")
    megabytes = credential.get("max_file_size_mb", DEFAULT_MAX_MB)
    if type(megabytes) is not int or not 1 <= megabytes <= MAX_MB:
        raise ConnectorPermissionError(
            f"The largest Egnyte file size must be between 1 and {MAX_MB} MB"
        )
    return EgnyteConfig(
        domain=domain,
        folders=tuple(sorted(set(folders))),
        file_types=tuple(sorted({str(kind).lower() for kind in types})),
        max_bytes=megabytes * 1024 * 1024,
    )


def require_folders(config: EgnyteConfig) -> EgnyteConfig:
    if not config.folders:
        raise ConnectorPermissionError("Choose at least one Egnyte folder to sync")
    if len(config.folders) > MAX_FOLDERS:
        raise ConnectorPermissionError(f"Choose at most {MAX_FOLDERS} Egnyte folders")
    return config
