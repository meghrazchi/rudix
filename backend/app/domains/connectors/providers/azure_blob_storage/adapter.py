"""Azure Blob Storage adapter: the full pass and the changes are both a listing.

The change feed of Azure is off by default and lies in a system container that a SAS for
documents does not open. A listing shows new and changed files at once but not what is gone, so
every run that is not a full pass asks for one next.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

import httpx

from app.domains.connectors.providers.azure_blob_storage.client import MAX_RESULTS, BlobClient
from app.domains.connectors.providers.azure_blob_storage.config import parse_config
from app.domains.connectors.providers.azure_blob_storage.normalizer import (
    container_of,
    file_name,
    item_id,
    normalize,
)
from app.domains.connectors.providers.azure_blob_storage.sas import is_container_name, parse_sas
from app.domains.connectors.schemas.connectors import NormalizedExternalItem
from app.domains.connectors.sdk.models import ExternalSource
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorProviderAdapter,
    ConnectorProviderUnavailableError,
    DeltaItem,
    DeltaPage,
    ItemPage,
    SourcePage,
)

_CURSOR_VERSION = 1
# Requests of one page while nothing but other files (images, logs) is found.
_MAX_REQUESTS = 10


class AzureBlobStorageAdapter(ConnectorProviderAdapter):
    # The id holds a digest of the path, the metadata the path itself.
    download_needs_metadata = True

    def __init__(self, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._transport = transport

    def key_expires_at(self, credential: dict) -> datetime | None:
        return parse_sas(credential).expires_at

    async def list_items(
        self,
        *,
        organization_id: str,
        connection_id: str,
        external_source_id: str | None,
        provider_source_id: str | None,
        decrypted_credential: dict,
        cursor: dict,
        page_size: int,
    ) -> ItemPage:
        items, following = await self._page(
            "full",
            organization_id=organization_id,
            connection_id=connection_id,
            source_id=provider_source_id,
            credential=decrypted_credential,
            cursor=cursor,
            page_size=page_size,
        )
        return ItemPage(items=items, next_cursor=following, has_more=following is not None)

    async def delta_sync(
        self,
        *,
        organization_id: str,
        connection_id: str,
        external_source_id: str | None,
        provider_source_id: str | None,
        decrypted_credential: dict,
        cursor: dict,
        page_size: int,
    ) -> DeltaPage:
        items, following = await self._page(
            "delta",
            organization_id=organization_id,
            connection_id=connection_id,
            source_id=provider_source_id,
            credential=decrypted_credential,
            cursor=cursor,
            page_size=page_size,
        )
        return DeltaPage(
            items=[DeltaItem(item.provider_item_id, item=item) for item in items],
            next_cursor=following,
            has_more=following is not None,
            # Only a full pass finds deleted, renamed, moved, and archived files.
            full_pass_needed=following is None,
        )

    async def _page(
        self,
        kind: str,
        *,
        organization_id: str,
        connection_id: str,
        source_id: str | None,
        credential: dict[str, Any],
        cursor: dict[str, Any],
        page_size: int,
    ) -> tuple[list[NormalizedExternalItem], dict[str, Any] | None]:
        """One page of files and the cursor of the next one, None after the last container."""
        config = parse_config(credential, source_id=source_id)
        # The cursor of the run before starts this one, and settings can change while a run
        # waits. Its place then belongs to another list, and this one starts at the top.
        run = {"v": _CURSOR_VERSION, "pass": kind, "settings": config.fingerprint()}
        position, marker = 0, None
        if cursor.items() >= run.items():
            position, marker = int(cursor["container"]), cursor["marker"]
        organization, connection = UUID(organization_id), UUID(connection_id)
        found: list[NormalizedExternalItem] = []
        limit = page_size
        async with BlobClient(config.sas, self._transport) as client:
            for _ in range(_MAX_REQUESTS):
                container = config.containers[position]
                listing = await client.list_blobs(
                    container, prefix=config.prefix, limit=limit, marker=marker
                )
                if listing.marker is not None and listing.marker == marker:
                    raise ConnectorProviderUnavailableError("Azure Blob Storage repeated a page")
                for blob in listing.blobs:
                    item = normalize(
                        blob,
                        container,
                        config,
                        organization_id=organization,
                        connection_id=connection,
                    )
                    if item is not None:
                        found.append(item)
                marker = listing.marker
                if marker is None:
                    position += 1
                if found or position == len(config.containers):
                    break
                limit = MAX_RESULTS
        if position == len(config.containers):
            return found, None
        return found, {**run, "container": position, "marker": marker}

    async def download_file_content(
        self,
        *,
        provider_item_id: str,
        mime_type: str | None,
        decrypted_credential: dict,
        metadata: dict[str, Any] | None = None,
    ) -> tuple[bytes, str, str] | None:
        container = container_of(provider_item_id)
        path = str((metadata or {}).get("path") or "")
        if item_id(container, path) != provider_item_id:
            raise ConnectorContentError("The path of this Azure file is not known")
        # The SAS or the settings may have changed since the file was listed.
        if not parse_sas(decrypted_credential).opens(container):
            return None
        config = parse_config(decrypted_credential, source_id=container)
        name = file_name(path)
        resolved = config.mime_for(name)
        if resolved is None or not path.startswith(config.prefix):
            return None
        async with BlobClient(config.sas, self._transport) as client:
            content = await client.read_blob(container, path, config.max_bytes)
        return None if content is None else (content, name, resolved)

    async def discover_sources(
        self,
        *,
        decrypted_credential: dict,
        query: str | None = None,
        cursor: str | None = None,
        page_size: int = 50,
    ) -> SourcePage:
        """The container of the SAS, or those of the account whose names start with ``query``."""
        sas = parse_sas(decrypted_credential)
        wanted = (query or "").strip().lower()
        async with BlobClient(sas, self._transport) as client:
            if sas.container is not None:
                # This is also the check of a new SAS.
                await client.list_blobs(sas.container, limit=1, marker=None)
                names, following = [sas.container], None
            else:
                names, following = await client.list_containers(
                    prefix=wanted, limit=page_size, marker=cursor
                )
        return SourcePage(
            sources=[
                ExternalSource(
                    provider_source_id=name,
                    name=name,
                    source_type="container",
                    url=f"https://{sas.host}/{name}",
                )
                for name in names
                if name.startswith(wanted) and is_container_name(name)
            ],
            next_cursor=following,
        )
