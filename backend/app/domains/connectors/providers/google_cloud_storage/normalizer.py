"""Pure functions: Cloud Storage objects to ``NormalizedExternalItem``."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote
from uuid import UUID

from app.domains.connectors.providers.google_cloud_storage.config import StorageConfig, mime_for
from app.domains.connectors.schemas.access import ItemAccess
from app.domains.connectors.schemas.connectors import NormalizedExternalItem
from app.domains.connectors.sdk.content_hash import hash_text
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorProviderUnavailableError,
)
from app.models.enums import ExternalItemType, ExternalItemVisibility

PROVIDER_KEY = "google_cloud_storage"
_MAX_URL = 2048
_NO_TIME = datetime(1970, 1, 1, tzinfo=UTC)
# Bucket policies, object lists, groups, and conditions decide together who can read, and
# reading them needs a scope that may also change them. So nobody is named: closed.
_ACCESS = ItemAccess.unknown()


def require(entry: Any, field: str) -> str:
    value = entry.get(field) if isinstance(entry, dict) else None
    if not isinstance(value, str) or not value:
        raise ConnectorProviderUnavailableError(
            f"Google Cloud Storage sent an entry without {field}"
        )
    return value


def object_id(bucket: str, name: str) -> str:
    """Ids are written to logs and names are not, so the id holds a digest of the name."""
    return f"{bucket}/{hash_text(name)}"


def bucket_of(item_id: str) -> str:
    bucket, slash, _ = item_id.partition("/")
    if not slash:
        raise ConnectorContentError("This is not a Google Cloud Storage file")
    return bucket


def _size(entry: Mapping[str, Any]) -> int | None:
    value = str(entry.get("size", ""))
    return int(value) if value.isdecimal() else None


def _updated(entry: Mapping[str, Any]) -> datetime:
    try:
        return datetime.fromisoformat(str(entry.get("updated")))
    except ValueError:
        return _NO_TIME


def content_version(entry: Mapping[str, Any]) -> str:
    """Changes with the content. The same bytes uploaded again keep it where Google tells a
    checksum; objects under a customer's own key have none, their generation counts."""
    for field in ("md5Hash", "crc32c"):
        if entry.get(field):
            return f"{field}:{entry[field]}:{entry.get('size')}"
    return f"generation:{require(entry, 'generation')}"


def source_url(bucket: str, name: str) -> str:
    """Google's signed-in browser address of an object."""
    url = f"https://storage.cloud.google.com/{bucket}/{quote(name)}"
    if len(url) > _MAX_URL:
        return f"https://console.cloud.google.com/storage/browser/{bucket}"
    return url


def normalize(
    entry: Mapping[str, Any],
    config: StorageConfig,
    *,
    organization_id: UUID,
    connection_id: UUID,
) -> NormalizedExternalItem | None:
    """A document, or None for an object that is not synced."""
    name = require(entry, "name")
    mime_type = mime_for(name, config.file_types)
    size = _size(entry)
    if (
        mime_type is None
        or size == 0
        or (size or 0) > config.max_bytes
        # Encrypted with a key that only the customer has.
        or entry.get("customerEncryption")
    ):
        return None
    return NormalizedExternalItem(
        organization_id=organization_id,
        connection_id=connection_id,
        provider_key=PROVIDER_KEY,
        provider_item_id=object_id(config.bucket, name),
        item_type=ExternalItemType.cloud_file,
        title=name.rpartition("/")[2][:1024],
        source_url=source_url(config.bucket, name),
        content_hash=hash_text(content_version(entry)),
        updated_at=_updated(entry),
        sync_version=1,
        mime_type=mime_type,
        visibility=ExternalItemVisibility.restricted,
        acl_hash=_ACCESS.digest(),
        metadata={"path": name, "size": size},
        access=_ACCESS,
    )
