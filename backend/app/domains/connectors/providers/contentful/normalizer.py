"""Entries and assets to ``NormalizedExternalItem``. Pure functions."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from app.domains.connectors.providers.contentful.access import item_access
from app.domains.connectors.providers.contentful.client import file_url
from app.domains.connectors.providers.contentful.config import Account, Settings
from app.domains.connectors.providers.contentful.registration import PROVIDER_KEY
from app.domains.connectors.providers.contentful.render import (
    Linked,
    Source,
    Writer,
    asset_title,
    title_of,
    type_of,
)
from app.domains.connectors.providers.contentful.schema import ident, one_line
from app.domains.connectors.schemas.connectors import NormalizedExternalItem
from app.domains.connectors.sdk.content_hash import hash_dict, hash_text
from app.models.enums import ExternalItemType, ExternalItemVisibility

ENTRY_PREFIX = "entry:"
ASSET_PREFIX = "asset:"
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


@dataclass(frozen=True)
class Scope:
    """Whose item this is."""

    organization_id: UUID
    connection_id: UUID
    external_source_id: UUID | None = None


@dataclass(frozen=True)
class AssetFile:
    name: str
    url: str
    size: int
    mime_type: str


def asset_file(asset: Mapping[str, Any], account: Account, settings: Settings) -> AssetFile | None:
    """The file of an asset, when it is one Rudix takes: type, size, and host."""
    fields = asset.get("fields")
    file = fields.get("file") if isinstance(fields, dict) else None
    if not isinstance(file, dict):
        return None
    name = one_line(file.get("fileName")).replace("/", "_").replace("\\", "_")
    mime = settings.mime_for(name)
    url = file_url(file.get("url"), account.region)
    details = file.get("details")
    size = details.get("size") if isinstance(details, dict) else None
    size = size if isinstance(size, int) else 0
    if mime is None or url is None or size > settings.max_bytes:
        return None
    return AssetFile(name[-200:], url, size, mime)


def _updated(resource: Mapping[str, Any]) -> datetime:
    system = resource.get("sys")
    value = system.get("updatedAt") if isinstance(system, dict) else None
    try:
        found = datetime.fromisoformat(str(value))
    except ValueError:
        return _EPOCH
    return found if found.tzinfo else found.replace(tzinfo=UTC)


def _item(
    scope: Scope, settings: Settings, resource: Mapping[str, Any], **fields: Any
) -> NormalizedExternalItem:
    return NormalizedExternalItem(
        organization_id=scope.organization_id,
        connection_id=scope.connection_id,
        external_source_id=scope.external_source_id,
        provider_key=PROVIDER_KEY,
        updated_at=_updated(resource),
        sync_version=1,
        visibility=ExternalItemVisibility.org_wide
        if settings.open_to_all
        else ExternalItemVisibility.restricted,
        access=item_access(settings.open_to_all),
        **fields,
    )


def entry_item(
    entry: Mapping[str, Any],
    source: Source,
    linked: Linked,
    scope: Scope,
    account: Account,
    settings: Settings,
) -> NormalizedExternalItem:
    key = ident(entry)
    return _item(
        scope,
        settings,
        entry,
        provider_item_id=ENTRY_PREFIX + key,
        item_type=ExternalItemType.record,
        title=title_of(entry, source)[:1024],
        source_url=account.app_url(f"entries/{key}"),
        content_hash=hash_text(Writer(source, linked).document(entry)),
        mime_type="text/plain",
        metadata={"content_type": type_of(entry)},
    )


def asset_item(
    asset: Mapping[str, Any], file: AssetFile, scope: Scope, account: Account, settings: Settings
) -> NormalizedExternalItem:
    key = ident(asset)
    title = asset_title(asset) or file.name
    return _item(
        scope,
        settings,
        asset,
        provider_item_id=ASSET_PREFIX + key,
        item_type=ExternalItemType.cloud_file,
        title=title[:1024],
        source_url=account.app_url(f"assets/{key}"),
        content_hash=hash_dict([title, file.name, file.url, file.size]),
        mime_type=file.mime_type,
        metadata={"file_name": file.name, "size": file.size},
    )
