"""Coda adapter: joins settings, client, and listing for the sync engine."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any
from uuid import UUID

import httpx

from app.domains.connectors.providers.coda.client import coda_client, workspace_of_key
from app.domains.connectors.providers.coda.config import parse_settings, require_sources
from app.domains.connectors.providers.coda.content import read_content
from app.domains.connectors.providers.coda.members import read_members
from app.domains.connectors.providers.coda.normalizer import Scope
from app.domains.connectors.providers.coda.presence import Presence
from app.domains.connectors.providers.coda.sources import list_sources
from app.domains.connectors.providers.coda.walker import Memory, State, Walker
from app.domains.connectors.schemas.access import GroupMembers
from app.domains.connectors.schemas.connectors import NormalizedExternalItem
from app.domains.connectors.services.provider_adapter import (
    ConnectorProviderAdapter,
    DeltaItem,
    DeltaPage,
    ItemPage,
    MissingItem,
    SourcePage,
)


class CodaConnectorAdapter(ConnectorProviderAdapter):
    download_needs_metadata = True
    # The docs of a folder are listed by activity, so one can slip past while they are read.
    listing_may_omit = True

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
        settings = require_sources(
            parse_settings(decrypted_credential, source_id=provider_source_id)
        )
        scope = Scope(
            UUID(organization_id),
            UUID(connection_id),
            UUID(external_source_id) if external_source_id else None,
        )
        async with coda_client(decrypted_credential, self._memory.pace, self._transport) as client:
            walker = Walker(client, decrypted_credential, settings, self._memory, scope)
            return await walker.page(kind, cursor, page_size)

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
        metadata: dict[str, Any] | None = None,
    ) -> tuple[bytes, str, str] | None:
        async with coda_client(decrypted_credential, self._memory.pace, self._transport) as client:
            return await read_content(
                client, self._memory, decrypted_credential, provider_item_id, metadata or {}
            )

    async def find_gone(
        self,
        *,
        items: Sequence[MissingItem],
        provider_source_id: str | None,
        decrypted_credential: dict,
    ) -> set[str]:
        settings = require_sources(
            parse_settings(decrypted_credential, source_id=provider_source_id)
        )
        async with coda_client(decrypted_credential, self._memory.pace, self._transport) as client:
            presence = Presence(client, decrypted_credential, settings, self._memory)
            return await presence.gone(items)

    async def fetch_group_members(
        self, *, group_ids: Sequence[str], decrypted_credential: dict
    ) -> list[GroupMembers]:
        settings = parse_settings(decrypted_credential)
        async with coda_client(decrypted_credential, self._memory.pace, self._transport) as client:
            workspace = settings.workspace_id or await workspace_of_key(client)
            return await read_members(client, group_ids, workspace)

    async def discover_sources(
        self,
        *,
        decrypted_credential: dict,
        query: str | None = None,
        cursor: str | None = None,
        page_size: int = 50,
    ) -> SourcePage:
        settings = parse_settings(decrypted_credential)
        async with coda_client(decrypted_credential, self._memory.pace, self._transport) as client:
            workspace = settings.workspace_id or await workspace_of_key(client)
            return await list_sources(client, workspace, query=query, cursor=cursor)
