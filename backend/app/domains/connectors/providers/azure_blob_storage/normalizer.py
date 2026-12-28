"""Pure functions: a listed blob to ``NormalizedExternalItem``."""

from __future__ import annotations

from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from urllib.parse import quote
from uuid import UUID

from app.domains.connectors.providers.azure_blob_storage.config import (
    BlobConfig,
    has_dot_segment,
)
from app.domains.connectors.providers.azure_blob_storage.listing import Blob
from app.domains.connectors.providers.azure_blob_storage.sas import is_container_name
from app.domains.connectors.schemas.access import ItemAccess
from app.domains.connectors.schemas.connectors import NormalizedExternalItem
from app.domains.connectors.sdk.content_hash import hash_text
from app.domains.connectors.services.provider_adapter import ConnectorContentError
from app.models.enums import ExternalItemType, ExternalItemVisibility

PROVIDER_KEY = "azure_blob_storage"
_MAX_URL = 2048
_NO_TIME = datetime(1970, 1, 1, tzinfo=UTC)
# Roles, their conditions, access lists of folders, keys, and SAS decide together who can read. A
# read-only SAS sees none of the roles, so nobody is named: closed, also for a public container.
_ACCESS = ItemAccess.unknown()


def item_id(container: str, name: str) -> str:
    """Ids are written to logs and names are not, so the id holds a digest of the name."""
    return f"{container}/{hash_text(name)}"


def container_of(provider_item_id: str) -> str:
    container = provider_item_id.partition("/")[0]
    if not is_container_name(container):
        raise ConnectorContentError("This is not an Azure Blob Storage file")
    return container


def file_name(name: str) -> str:
    """The last part of the path, without control characters."""
    last = name.rpartition("/")[2]
    return "".join(" " if ord(char) < 32 or ord(char) == 127 else char for char in last).strip()


def source_url(host: str, container: str, name: str) -> str:
    """The address of the file at Azure, without the SAS."""
    address = f"https://{host}/{container}/{quote(name)}"
    return address if len(address) <= _MAX_URL else f"https://{host}/{container}"


def normalize(
    blob: Blob, container: str, config: BlobConfig, *, organization_id: UUID, connection_id: UUID
) -> NormalizedExternalItem | None:
    """The item, or None for a blob that is not synced."""
    title = file_name(blob.name)
    mime_type = config.mime_for(title)
    if mime_type is None or not blob.readable or has_dot_segment(blob.name):
        return None
    if blob.size == 0 or (blob.size or 0) > config.max_bytes:
        return None
    return NormalizedExternalItem(
        organization_id=organization_id,
        connection_id=connection_id,
        provider_key=PROVIDER_KEY,
        provider_item_id=item_id(container, blob.name),
        item_type=ExternalItemType.cloud_file,
        title=title,
        source_url=source_url(config.sas.host, container, blob.name),
        # The ETag stays the same when only the tier or the tags change.
        content_hash=hash_text(f"{blob.etag or blob.last_modified}:{blob.size}"),
        updated_at=_moment(blob.last_modified),
        sync_version=1,
        mime_type=mime_type,
        visibility=ExternalItemVisibility.restricted,
        acl_hash=_ACCESS.digest(),
        metadata={"path": blob.name, "size": blob.size},
        access=_ACCESS,
    )


def _moment(value: str) -> datetime:
    try:
        moment = parsedate_to_datetime(value)
    except ValueError:
        return _NO_TIME
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)
