"""Pure functions: Box JSON to ``NormalizedExternalItem``."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from app.domains.connectors.providers.box.access import parse_time
from app.domains.connectors.providers.box.config import MIME_TYPES, BoxConfig, is_box_id
from app.domains.connectors.schemas.access import ItemAccess
from app.domains.connectors.schemas.connectors import NormalizedExternalItem
from app.domains.connectors.sdk.content_hash import hash_dict
from app.domains.connectors.sdk.metadata import build_metadata
from app.models.enums import ExternalItemType, ExternalItemVisibility

_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


@dataclass(frozen=True)
class SyncScope:
    organization_id: UUID
    connection_id: UUID
    external_source_id: UUID | None


def provider_item_id(kind: str, box_id: str) -> str:
    """File and folder ids are separate number ranges in Box, so the kind is part of the id."""
    return f"{kind}:{box_id}"


def wanted_file(entry: dict[str, Any], config: BoxConfig) -> bool:
    size = entry.get("size")
    return (
        is_box_id(entry.get("id"))
        and entry.get("item_status") in (None, "active")
        and config.extension(str(entry.get("name") or "")) is not None
        and isinstance(size, int)
        and 0 < size <= config.max_bytes
    )


def _content_hash(entry: dict[str, Any]) -> str:
    """Changes only when the bytes change: the sha1, else the version id."""
    if sha1 := entry.get("sha1"):
        return hash_dict({"sha1": sha1})
    version = entry.get("file_version")
    if isinstance(version, dict) and version.get("id"):
        return hash_dict({"version": version["id"]})
    return hash_dict({"modified_at": entry.get("modified_at"), "size": entry.get("size")})


def normalize_entry(
    kind: str,
    entry: dict[str, Any],
    *,
    scope: SyncScope,
    parent_id: str | None,
    root_id: str | None,
    access: ItemAccess,
    config: BoxConfig,
) -> NormalizedExternalItem:
    box_id = str(entry["id"])
    name = str(entry.get("name") or "").strip() or f"Box {kind} {box_id}"
    extension = config.extension(name) if kind == "file" else None
    return NormalizedExternalItem(
        organization_id=scope.organization_id,
        connection_id=scope.connection_id,
        external_source_id=scope.external_source_id,
        provider_key="box",
        provider_item_id=provider_item_id(kind, box_id),
        item_type=ExternalItemType.cloud_file if kind == "file" else ExternalItemType.folder,
        title=name[:1024],
        source_url=f"https://app.box.com/{kind}/{box_id}",
        # A folder has no embedded text; name and parent in its hash keep its row current.
        content_hash=(
            _content_hash(entry)
            if kind == "file"
            else hash_dict({"folder": box_id, "name": name, "parent": parent_id})
        ),
        updated_at=parse_time(entry.get("modified_at")) or _EPOCH,
        sync_version=1,
        provider_parent_id=provider_item_id("folder", parent_id) if parent_id else None,
        root_provider_item_id=provider_item_id("folder", root_id) if root_id else None,
        mime_type=MIME_TYPES[extension] if extension else None,
        visibility=ExternalItemVisibility.restricted,
        acl_hash=access.digest(),
        access=access,
        metadata=build_metadata(size=entry.get("size"), etag=entry.get("etag")),
    )
