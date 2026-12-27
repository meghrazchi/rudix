"""Pure functions: Dropbox metadata to ``NormalizedExternalItem``."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote
from uuid import UUID

from app.domains.connectors.schemas.access import ItemAccess
from app.domains.connectors.schemas.connectors import NormalizedExternalItem
from app.domains.connectors.sdk.content_hash import hash_text
from app.domains.connectors.services.provider_adapter import ConnectorProviderUnavailableError
from app.models.enums import ExternalItemType, ExternalItemVisibility

PROVIDER_KEY = "dropbox"
_NO_TIME = datetime(1970, 1, 1, tzinfo=UTC)


def require(entry: Mapping[str, Any], field: str) -> str:
    value = entry.get(field)
    if not isinstance(value, str) or not value:
        raise ConnectorProviderUnavailableError(f"Dropbox entry has no {field}")
    return value


def scope_of(entry: Mapping[str, Any]) -> str | None:
    """The innermost shared folder that decides who can read the entry."""
    sharing = entry.get("sharing_info") or {}
    scope = sharing.get("shared_folder_id") or sharing.get("parent_shared_folder_id")
    return str(scope) if scope else None


def normalize(
    entry: Mapping[str, Any],
    *,
    organization_id: UUID,
    connection_id: UUID,
    access: ItemAccess,
    mime_type: str | None,
) -> NormalizedExternalItem:
    """A file (``mime_type`` set) or a folder."""
    item_id = require(entry, "id")
    path = str(entry.get("path_display") or entry.get("path_lower") or "")
    is_file = entry.get(".tag") == "file"
    revision = f"{entry.get('content_hash') or ''}:{entry.get('rev') or ''}"
    modified = entry.get("server_modified")
    return NormalizedExternalItem(
        organization_id=organization_id,
        connection_id=connection_id,
        provider_key=PROVIDER_KEY,
        provider_item_id=item_id,
        item_type=ExternalItemType.cloud_file if is_file else ExternalItemType.folder,
        title=require(entry, "name")[:1024],
        source_url=f"https://www.dropbox.com/home{quote(path)}"[:2048],
        content_hash=hash_text(revision if is_file else item_id),
        updated_at=datetime.fromisoformat(modified) if modified else _NO_TIME,
        sync_version=1,
        mime_type=mime_type,
        visibility=ExternalItemVisibility.restricted,
        acl_hash=access.digest(),
        metadata={"size": entry.get("size"), "rev": entry.get("rev")} if is_file else {},
        access=access,
    )
