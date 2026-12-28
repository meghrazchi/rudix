"""Pure functions: Egnyte folders and files to ``NormalizedExternalItem``."""

from __future__ import annotations

import re
from collections.abc import Mapping
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import Any
from uuid import UUID

from app.domains.connectors.providers.egnyte.config import FOLDER_ID_PATTERN
from app.domains.connectors.schemas.access import ItemAccess
from app.domains.connectors.schemas.connectors import NormalizedExternalItem
from app.domains.connectors.sdk.content_hash import hash_text
from app.domains.connectors.services.provider_adapter import ConnectorProviderUnavailableError
from app.models.enums import ExternalItemType, ExternalItemVisibility

PROVIDER_KEY = "egnyte"
FILE = "file:"
FOLDER = "folder:"
_NO_TIME = datetime(1970, 1, 1, tzinfo=UTC)
_SHARED = "/shared/"


def require(entry: Mapping[str, Any], field: str) -> str:
    value = entry.get(field)
    if not isinstance(value, str) or not value.strip():
        raise ConnectorProviderUnavailableError(f"An Egnyte entry has no {field}")
    return value


def require_id(entry: Mapping[str, Any], field: str) -> str:
    value = require(entry, field)
    if re.fullmatch(FOLDER_ID_PATTERN, value) is None:
        raise ConnectorProviderUnavailableError(f"An Egnyte entry has no usable {field}")
    return value


def is_shared(path: str) -> bool:
    """Below /Shared. Private folders and the top level are never read."""
    return path.casefold().startswith(_SHARED) and ".." not in path.split("/")


def _time(entry: Mapping[str, Any]) -> datetime:
    """Files say it as an HTTP date, folders in milliseconds."""
    text = entry.get("last_modified")
    if isinstance(text, str):
        try:
            found = parsedate_to_datetime(text)
        except ValueError:
            pass
        else:
            return found if found.tzinfo else found.replace(tzinfo=UTC)
    for name in ("lastModified", "uploaded"):
        value = entry.get(name)
        if type(value) is int and 0 < value < 10**14:
            return datetime.fromtimestamp(value / 1000, tz=UTC)
    return _NO_TIME


def _item(
    entry: Mapping[str, Any],
    *,
    organization_id: UUID,
    connection_id: UUID,
    access: ItemAccess,
    **more: Any,
) -> NormalizedExternalItem:
    return NormalizedExternalItem(
        organization_id=organization_id,
        connection_id=connection_id,
        provider_key=PROVIDER_KEY,
        title=require(entry, "name")[:1024],
        updated_at=_time(entry),
        sync_version=1,
        visibility=ExternalItemVisibility.restricted,
        acl_hash=access.digest(),
        access=access,
        **more,
    )


def normalize_folder(
    entry: Mapping[str, Any], *, base_url: str, is_root: bool, **scope: Any
) -> NormalizedExternalItem:
    folder_id = require_id(entry, "folder_id")
    parent = entry.get("parent_id")
    return _item(
        entry,
        provider_item_id=f"{FOLDER}{folder_id}",
        item_type=ExternalItemType.folder,
        source_url=f"{base_url}/navigate/folder/{folder_id}",
        content_hash=hash_text(folder_id),
        provider_parent_id=f"{FOLDER}{parent}" if parent and not is_root else None,
        **scope,
    )


def normalize_file(
    entry: Mapping[str, Any], *, base_url: str, folder_id: str, mime_type: str, **scope: Any
) -> NormalizedExternalItem:
    file_id = require_id(entry, "group_id")
    checksum, version = entry.get("checksum"), entry.get("entry_id")
    # The same bytes give the same hash, wherever the file is and whatever it is called.
    revision = checksum or version or f"{entry.get('size')}:{entry.get('last_modified')}"
    return _item(
        entry,
        provider_item_id=f"{FILE}{file_id}",
        item_type=ExternalItemType.cloud_file,
        source_url=f"{base_url}/navigate/file/{file_id}",
        content_hash=hash_text(str(revision)),
        provider_parent_id=f"{FOLDER}{folder_id}",
        mime_type=mime_type,
        metadata={"name": entry.get("name"), "size": entry.get("size"), "sha512": checksum},
        **scope,
    )
