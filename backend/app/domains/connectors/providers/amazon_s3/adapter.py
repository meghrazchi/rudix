"""Amazon S3 adapter: the full pass and the changes are both a listing of the bucket.

S3 has no list of changes that a read-only key could read. A listing shows new and changed
objects at once but not what is gone, so every run that is not a full pass asks for one next.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

import httpx

from app.domains.connectors.providers.amazon_s3.client import MAX_KEYS, S3Client
from app.domains.connectors.providers.amazon_s3.config import S3Config, parse_config
from app.domains.connectors.providers.amazon_s3.normalizer import file_name, key_of, normalize
from app.domains.connectors.schemas.connectors import NormalizedExternalItem
from app.domains.connectors.services.provider_adapter import (
    ConnectorPermissionError,
    ConnectorProviderAdapter,
    ConnectorProviderUnavailableError,
    DeltaItem,
    DeltaPage,
    ItemPage,
)

_CURSOR_VERSION = 1
# Requests of one page while nothing but other files (images, logs) is found.
_MAX_REQUESTS = 10


class AmazonS3Adapter(ConnectorProviderAdapter):
    def __init__(self, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._transport = transport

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
            provider_source_id=provider_source_id,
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
            provider_source_id=provider_source_id,
            credential=decrypted_credential,
            cursor=cursor,
            page_size=page_size,
        )
        return DeltaPage(
            items=[DeltaItem(provider_item_id=i.provider_item_id, item=i) for i in items],
            next_cursor=following,
            has_more=following is not None,
            # Only a full pass finds deleted, renamed, and moved objects.
            full_pass_needed=following is None,
        )

    async def download_file_content(
        self,
        *,
        provider_item_id: str,
        mime_type: str | None,
        decrypted_credential: dict,
    ) -> tuple[bytes, str, str] | None:
        config = parse_config(decrypted_credential)
        key = key_of(provider_item_id)
        name = file_name(key)
        resolved = config.mime_for(name)
        # The settings may have changed since the object was listed.
        if resolved is None or not key.startswith(config.prefix):
            return None
        async with S3Client(config, self._transport) as client:
            content = await client.read_object(key, config.max_bytes)
        return None if content is None else (content, name, resolved)

    async def _page(
        self,
        kind: str,
        *,
        organization_id: str,
        connection_id: str,
        provider_source_id: str | None,
        credential: dict[str, Any],
        cursor: dict[str, Any],
        page_size: int,
    ) -> tuple[list[NormalizedExternalItem], dict[str, Any] | None]:
        if provider_source_id:
            # Going on would sync the whole folder for a part of it.
            raise ConnectorPermissionError("Amazon S3 connections have no separate sources")
        config = parse_config(credential)
        token = _token(cursor, kind, config)
        limit = page_size
        found: list[NormalizedExternalItem] = []
        async with S3Client(config, self._transport) as client:
            for _ in range(_MAX_REQUESTS):
                listing = await client.list_objects(token, limit)
                if listing.next_token is not None and listing.next_token == token:
                    raise ConnectorProviderUnavailableError("Amazon S3 repeated a page")
                token = listing.next_token
                for entry in listing.objects:
                    item = normalize(
                        entry,
                        config,
                        organization_id=UUID(organization_id),
                        connection_id=UUID(connection_id),
                    )
                    if item is not None:
                        found.append(item)
                if found or token is None:
                    break
                limit = MAX_KEYS
        if token is None:
            return found, None
        return found, {
            "v": _CURSOR_VERSION,
            "pass": kind,
            "config": config.fingerprint(),
            "token": token,
        }


def _token(cursor: dict[str, Any], kind: str, config: S3Config) -> str | None:
    """Where to go on; None starts at the beginning, as for a cursor of the run before or of
    other settings: a token belongs to one listing."""
    expected = {"v": _CURSOR_VERSION, "pass": kind, "config": config.fingerprint()}
    if any(cursor.get(name) != value for name, value in expected.items()):
        return None
    return str(cursor.get("token") or "") or None
