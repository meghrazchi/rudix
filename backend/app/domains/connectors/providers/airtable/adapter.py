"""Airtable adapter: joins settings, client, and listing for the sync engine."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any
from uuid import UUID

import httpx

from app.domains.connectors.providers.airtable.client import airtable_client
from app.domains.connectors.providers.airtable.config import parse_settings, require_bases
from app.domains.connectors.providers.airtable.content import read_content
from app.domains.connectors.providers.airtable.members import read_members
from app.domains.connectors.providers.airtable.normalizer import Scope
from app.domains.connectors.providers.airtable.sources import list_sources
from app.domains.connectors.providers.airtable.walker import Memory, State, Walker
from app.domains.connectors.schemas.access import GroupMembers
from app.domains.connectors.schemas.connectors import NormalizedExternalItem
from app.domains.connectors.services.provider_adapter import (
    ConnectorProviderAdapter,
    DeltaItem,
    DeltaPage,
    ItemPage,
    SourcePage,
)


class AirtableConnectorAdapter(ConnectorProviderAdapter):
    def __init__(self, *, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._transport = transport
        self._memory = Memory()

    async def _page(
        self,
        kind: str,
        *,
        organization_id: str,
        connection_id: str,
        external_source_id: str | None,
        provider_source_id: str | None,
        decrypted_credential: dict[str, Any],
        cursor: dict[str, Any],
        page_size: int,
    ) -> tuple[list[NormalizedExternalItem], State | None]:
        settings = require_bases(parse_settings(decrypted_credential, source_id=provider_source_id))
        scope = Scope(
            UUID(organization_id),
            UUID(connection_id),
            UUID(external_source_id) if external_source_id else None,
        )
        async with airtable_client(
            decrypted_credential, self._memory.pace, self._transport
        ) as client:
            walker = Walker(client, decrypted_credential, settings, self._memory, scope)
            return await walker.page(kind, cursor, max(1, page_size))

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
            external_source_id=external_source_id,
            provider_source_id=provider_source_id,
            decrypted_credential=decrypted_credential,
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
            external_source_id=external_source_id,
            provider_source_id=provider_source_id,
            decrypted_credential=decrypted_credential,
            cursor=cursor,
            page_size=page_size,
        )
        return DeltaPage(
            items=[DeltaItem(item.provider_item_id, item=item) for item in items],
            next_cursor=following,
            has_more=following is not None,
            # Only a full pass, with the engine's guard, removes what is gone.
            full_pass_needed=following is None,
        )

    async def download_file_content(
        self,
        *,
        provider_item_id: str,
        mime_type: str | None,
        decrypted_credential: dict,
    ) -> tuple[bytes, str, str] | None:
        settings = parse_settings(decrypted_credential)
        async with airtable_client(
            decrypted_credential, self._memory.pace, self._transport
        ) as client:
            return await read_content(
                client, settings, self._memory, decrypted_credential, provider_item_id
            )

    async def fetch_group_members(
        self, *, group_ids: Sequence[str], decrypted_credential: dict
    ) -> list[GroupMembers]:
        async with airtable_client(
            decrypted_credential, self._memory.pace, self._transport
        ) as client:
            return await read_members(client, group_ids)

    async def discover_sources(
        self,
        *,
        decrypted_credential: dict,
        query: str | None = None,
        cursor: str | None = None,
        page_size: int = 50,
    ) -> SourcePage:
        async with airtable_client(
            decrypted_credential, self._memory.pace, self._transport
        ) as client:
            return await list_sources(client, query=query, cursor=cursor)
