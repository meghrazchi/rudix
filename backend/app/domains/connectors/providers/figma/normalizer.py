"""Pure functions: Figma JSON to ``NormalizedExternalItem``.

Figma's public API does not say who may open a file: it only shows the role of the signed-in
person and the kind of link sharing. So every item is ``unknown``, which is closed.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

from app.domains.connectors.providers.figma.documents import (
    EPOCH,
    clean,
    comments_title,
    parse_time,
)
from app.domains.connectors.schemas.access import ItemAccess
from app.domains.connectors.schemas.connectors import NormalizedExternalItem
from app.domains.connectors.sdk.content_hash import hash_dict
from app.models.enums import ExternalItemType, ExternalItemVisibility

# "Comments on " has to fit in front of it.
_MAX_NAME = 1000


@dataclass(frozen=True)
class SyncScope:
    organization_id: UUID
    connection_id: UUID
    external_source_id: UUID | None


def file_id(key: str) -> str:
    return f"file:{key}"


def comments_id(key: str) -> str:
    return f"comments:{key}"


def folder_id(figma_id: str) -> str:
    return f"folder:{figma_id}"


def file_name(entry: dict[str, Any]) -> str:
    return clean(entry.get("name"))[:_MAX_NAME].strip() or "Figma file"


def _item(
    scope: SyncScope,
    *,
    item_id: str,
    kind: ExternalItemType,
    title: str,
    url: str,
    content_hash: str,
    updated_at: datetime,
    parent: str | None,
) -> NormalizedExternalItem:
    access = ItemAccess.unknown()
    return NormalizedExternalItem(
        organization_id=scope.organization_id,
        connection_id=scope.connection_id,
        external_source_id=scope.external_source_id,
        provider_key="figma",
        provider_item_id=item_id,
        item_type=kind,
        title=title,
        source_url=url,
        content_hash=content_hash,
        updated_at=updated_at,
        sync_version=1,
        provider_parent_id=parent,
        mime_type=None if kind is ExternalItemType.folder else "text/plain",
        visibility=ExternalItemVisibility.restricted,
        acl_hash=access.digest(),
        access=access,
    )


def folder_item(
    scope: SyncScope, figma_id: str, name: object, parent: str | None
) -> NormalizedExternalItem:
    title = clean(name)[:_MAX_NAME].strip() or "Figma folder"
    return _item(
        scope,
        item_id=folder_id(figma_id),
        kind=ExternalItemType.folder,
        title=title,
        url=f"https://www.figma.com/files/project/{figma_id}",
        # A folder has no embedded text; name and parent in its hash keep its row current.
        content_hash=hash_dict({"folder": figma_id, "name": title, "parent": parent}),
        updated_at=EPOCH,
        parent=folder_id(parent) if parent else None,
    )


def file_item(scope: SyncScope, entry: dict[str, Any], parent: str) -> NormalizedExternalItem:
    """The hash comes from the listing: reading a file to compare it would cost the most."""
    key, name = str(entry["key"]), file_name(entry)
    return _item(
        scope,
        item_id=file_id(key),
        kind=ExternalItemType.cloud_file,
        title=name,
        url=f"https://www.figma.com/file/{key}",
        content_hash=hash_dict({"file": key, "name": name, "at": entry.get("last_modified")}),
        updated_at=parse_time(entry.get("last_modified")) or EPOCH,
        parent=folder_id(parent),
    )


def comments_item(
    scope: SyncScope, entry: dict[str, Any], *, text_hash: str, updated_at: datetime
) -> NormalizedExternalItem:
    key = str(entry["key"])
    return _item(
        scope,
        item_id=comments_id(key),
        kind=ExternalItemType.thread,
        title=comments_title(file_name(entry)),
        url=f"https://www.figma.com/file/{key}",
        content_hash=text_hash,
        updated_at=updated_at,
        parent=file_id(key),
    )
