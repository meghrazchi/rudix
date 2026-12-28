"""Pure functions: a listed object to ``NormalizedExternalItem``."""

from __future__ import annotations

import base64
import binascii
from datetime import UTC, datetime
from urllib.parse import quote
from uuid import UUID

from app.domains.connectors.providers.amazon_s3.access import object_access
from app.domains.connectors.providers.amazon_s3.config import S3Config, has_dot_segment
from app.domains.connectors.providers.amazon_s3.listing import S3Object
from app.domains.connectors.schemas.connectors import NormalizedExternalItem
from app.domains.connectors.sdk.content_hash import hash_text
from app.domains.connectors.services.provider_adapter import ConnectorContentError
from app.models.enums import ExternalItemType, ExternalItemVisibility

PROVIDER_KEY = "amazon_s3"
MAX_ID_LENGTH = 1024
_MAX_URL_LENGTH = 2048
_NO_TIME = datetime(1970, 1, 1, tzinfo=UTC)
# Not readable without a restore, which is a write. ``GLACIER_IR`` is readable at once.
_ARCHIVED = frozenset({"GLACIER", "DEEP_ARCHIVE"})


def item_id(key: str) -> str:
    """The key in base64: ids are logged, and a key is made of file and folder names. This
    also keeps keys apart that differ only in outer spaces, which ids lose."""
    return base64.urlsafe_b64encode(key.encode()).decode().rstrip("=")


def key_of(provider_item_id: str) -> str:
    padded = provider_item_id + "=" * (-len(provider_item_id) % 4)
    try:
        return base64.b64decode(padded, altchars=b"-_", validate=True).decode()
    except (binascii.Error, ValueError) as exc:
        raise ConnectorContentError("This is not an Amazon S3 file") from exc


def file_name(key: str) -> str:
    """The last part of the key, without the control characters S3 allows."""
    name = key.rpartition("/")[2]
    return "".join(" " if ord(char) < 32 or ord(char) == 127 else char for char in name).strip()


def console_url(config: S3Config, key: str) -> str:
    """The object in the AWS console, which asks for a sign-in."""
    region = config.region
    host = (
        "console.amazonaws-us-gov.com"
        if region.startswith("us-gov-")
        else f"{region}.console.aws.amazon.com"
    )
    address = (
        f"https://{host}/s3/object/{config.bucket}?region={region}&prefix={quote(key, safe='')}"
    )
    if len(address) > _MAX_URL_LENGTH:
        return f"https://{host}/s3/buckets/{config.bucket}?region={region}"
    return address


def normalize(
    entry: S3Object, config: S3Config, *, organization_id: UUID, connection_id: UUID
) -> NormalizedExternalItem | None:
    """The item, or None for an object that is not synced."""
    name = file_name(entry.key)
    mime_type = config.mime_for(name)
    if mime_type is None or not 0 < entry.size <= config.max_bytes:
        return None
    if entry.storage_class in _ARCHIVED or has_dot_segment(entry.key):
        return None
    provider_item_id = item_id(entry.key)
    if len(provider_item_id) > MAX_ID_LENGTH:
        return None
    access = object_access()
    return NormalizedExternalItem(
        organization_id=organization_id,
        connection_id=connection_id,
        provider_key=PROVIDER_KEY,
        provider_item_id=provider_item_id,
        item_type=ExternalItemType.cloud_file,
        title=name,
        source_url=console_url(config, entry.key),
        # The ETag changes with the content and not with metadata, tags, or storage class.
        content_hash=hash_text(f"{entry.etag or entry.last_modified}:{entry.size}"),
        updated_at=_moment(entry.last_modified),
        sync_version=1,
        mime_type=mime_type,
        visibility=ExternalItemVisibility.restricted,
        acl_hash=access.digest(),
        metadata={"size": entry.size, "etag": entry.etag},
        access=access,
    )


def _moment(value: str) -> datetime:
    try:
        moment = datetime.fromisoformat(value)
    except ValueError:
        return _NO_TIME
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)
