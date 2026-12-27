"""Which sites, libraries, and folders a connection reads."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class Scope:
    kind: str
    site_id: str | None = None
    drive_id: str | None = None
    folder_id: str | None = None
    # Several chosen sources, read one after the other.
    targets: tuple[Scope, ...] = ()

    @property
    def source_id(self) -> str:
        parts = (self.kind, self.site_id, self.drive_id, self.folder_id)
        return ":".join(part for part in parts if part)


def normalize_string_list(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    result: list[str] = []
    for raw in value:
        item = str(raw).strip()
        if item and item not in result:
            result.append(item)
    return result


def split_composite_id(value: str) -> tuple[str, list[str]]:
    parts = [part.strip() for part in value.split(":") if part.strip()]
    if not parts:
        raise ValueError("provider identifier must not be blank")
    return parts[0], parts[1:]


def parse_scope(provider_source_id: str | None, credential: dict[str, Any]) -> Scope | None:
    if provider_source_id:
        kind, parts = split_composite_id(provider_source_id)
        if kind == "site" and parts:
            return Scope(kind="site", site_id=parts[0])
        if kind == "drive" and parts:
            return Scope(kind="drive", drive_id=parts[0])
        if kind == "folder" and len(parts) >= 2:
            return Scope(kind="folder", drive_id=parts[0], folder_id=parts[1])
        raise ValueError(f"unsupported provider_source_id: {provider_source_id}")

    site_ids = normalize_string_list(credential.get("site_ids"))
    drive_ids = normalize_string_list(credential.get("drive_ids"))
    folder_ids = normalize_string_list(credential.get("folder_ids"))

    # The narrowest kind of choice counts: folders, else drives, else sites.
    scopes: tuple[Scope, ...] = ()
    if folder_ids:
        # Folder IDs in config are expected to be Graph composite ids.
        scopes = tuple(_folder_scope(value) for value in folder_ids)
    elif drive_ids:
        scopes = tuple(_single_scope(value, "drive") for value in drive_ids)
    elif site_ids:
        scopes = tuple(_single_scope(value, "site") for value in site_ids)
    if len(scopes) > 1:
        return Scope(kind="many", targets=scopes)
    return scopes[0] if scopes else None


def _folder_scope(value: str) -> Scope:
    kind, parts = split_composite_id(value)
    if kind != "folder" or len(parts) < 2:
        raise ValueError("folder_ids must use the folder:<drive_id>:<folder_id> format")
    return Scope(kind="folder", drive_id=parts[0], folder_id=parts[1])


def _single_scope(value: str, wanted: str) -> Scope:
    kind, parts = split_composite_id(value)
    if kind != wanted or not parts:
        raise ValueError(f"{wanted}_ids must use the {wanted}:<{wanted}_id> format")
    if wanted == "site":
        return Scope(kind="site", site_id=parts[0])
    return Scope(kind="drive", drive_id=parts[0])


def source_id(drive_id: str, folder_id: str | None) -> str:
    return f"folder:{drive_id}:{folder_id}" if folder_id else f"drive:{drive_id}"
