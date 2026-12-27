"""Trello adapter: joins settings, client, and passes for the sync engine.

A delta reads all cards too and reports them as changed or new. It cannot name removed cards,
so it asks for a full pass, which the engine's delete guard watches over.
"""

from __future__ import annotations

from collections.abc import Sequence
from uuid import UUID

import httpx

from app.domains.connectors.providers.trello.client import trello_client
from app.domains.connectors.providers.trello.config import parse_settings, require_boards
from app.domains.connectors.providers.trello.download import read_content
from app.domains.connectors.providers.trello.members import read_members
from app.domains.connectors.providers.trello.normalizer import Scope
from app.domains.connectors.providers.trello.passes import Page, State, read_page
from app.domains.connectors.providers.trello.sources import list_sources
from app.domains.connectors.schemas.access import GroupMembers
from app.domains.connectors.services.provider_adapter import (
    ConnectorProviderAdapter,
    DeltaItem,
    DeltaPage,
    ItemPage,
    SourcePage,
)


class TrelloConnectorAdapter(ConnectorProviderAdapter):
    """Keeps nothing between calls."""

    def __init__(self, *, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._transport = transport

    async def _page(
        self,
        mode: str,
        *,
        organization_id: str,
        connection_id: str,
        external_source_id: str | None,
        provider_source_id: str | None,
        credential: dict,
        cursor: State,
        page_size: int,
    ) -> Page:
        settings = require_boards(parse_settings(credential, source_id=provider_source_id))
        scope = Scope(
            UUID(organization_id),
            UUID(connection_id),
            UUID(external_source_id) if external_source_id else None,
        )
        async with trello_client(credential, self._transport) as client:
            return await read_page(client, settings, scope, cursor, mode, page_size)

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
        page = await self._page(
            "full",
            organization_id=organization_id,
            connection_id=connection_id,
            external_source_id=external_source_id,
            provider_source_id=provider_source_id,
            credential=decrypted_credential,
            cursor=cursor,
            page_size=page_size,
        )
        return ItemPage(items=page.items, next_cursor=page.state, has_more=page.state is not None)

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
        page = await self._page(
            "delta",
            organization_id=organization_id,
            connection_id=connection_id,
            external_source_id=external_source_id,
            provider_source_id=provider_source_id,
            credential=decrypted_credential,
            cursor=cursor,
            page_size=page_size,
        )
        return DeltaPage(
            items=[DeltaItem(item.provider_item_id, item=item) for item in page.items],
            next_cursor=page.state,
            has_more=page.state is not None,
            full_pass_needed=page.state is None,
        )

    async def download_file_content(
        self,
        *,
        provider_item_id: str,
        mime_type: str | None,
        decrypted_credential: dict,
    ) -> tuple[bytes, str, str] | None:
        settings = parse_settings(decrypted_credential)
        async with trello_client(decrypted_credential, self._transport) as client:
            return await read_content(client, settings, provider_item_id)

    async def fetch_group_members(
        self, *, group_ids: Sequence[str], decrypted_credential: dict
    ) -> list[GroupMembers]:
        if not group_ids:
            return []
        async with trello_client(decrypted_credential, self._transport) as client:
            return await read_members(client, group_ids)

    async def discover_sources(
        self,
        *,
        decrypted_credential: dict,
        query: str | None = None,
        cursor: str | None = None,
        page_size: int = 50,
    ) -> SourcePage:
        async with trello_client(decrypted_credential, self._transport) as client:
            return await list_sources(client, query=query, cursor=cursor, page_size=page_size)
