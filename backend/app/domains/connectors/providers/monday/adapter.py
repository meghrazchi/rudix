"""monday.com adapter: joins settings, client, and passes for the sync engine."""

from __future__ import annotations

from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from uuid import UUID

import httpx

from app.domains.connectors.providers.monday.access import account_of, own_account
from app.domains.connectors.providers.monday.client import monday_client
from app.domains.connectors.providers.monday.config import parse_settings, require_boards
from app.domains.connectors.providers.monday.delta_pass import delta_page
from app.domains.connectors.providers.monday.download import read_content
from app.domains.connectors.providers.monday.full_pass import full_page
from app.domains.connectors.providers.monday.members import read_members
from app.domains.connectors.providers.monday.normalizer import Scope
from app.domains.connectors.providers.monday.queries import ACCOUNT_KEY, OWN_ACCOUNT
from app.domains.connectors.providers.monday.reader import Memory, Reader
from app.domains.connectors.providers.monday.sources import list_sources
from app.domains.connectors.schemas.access import GroupMembers
from app.domains.connectors.services.provider_adapter import (
    ConnectorProviderAdapter,
    DeltaPage,
    ItemPage,
    SourcePage,
)


class MondayConnectorAdapter(ConnectorProviderAdapter):
    def __init__(self, *, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._transport = transport
        self._memory = Memory()

    @asynccontextmanager
    async def _reader(
        self,
        organization_id: str,
        connection_id: str,
        external_source_id: str | None,
        provider_source_id: str | None,
        credential: dict,
    ) -> AsyncIterator[Reader]:
        settings = require_boards(parse_settings(credential, source_id=provider_source_id))
        scope = Scope(
            UUID(organization_id),
            UUID(connection_id),
            UUID(external_source_id) if external_source_id else None,
        )
        async with monday_client(credential, self._transport) as client:
            yield Reader(client, credential, settings, self._memory, scope)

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
        async with self._reader(
            organization_id,
            connection_id,
            external_source_id,
            provider_source_id,
            decrypted_credential,
        ) as reader:
            return await full_page(reader, cursor, max(1, page_size))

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
        async with self._reader(
            organization_id,
            connection_id,
            external_source_id,
            provider_source_id,
            decrypted_credential,
        ) as reader:
            return await delta_page(reader, cursor, max(1, page_size))

    async def download_file_content(
        self,
        *,
        provider_item_id: str,
        mime_type: str | None,
        decrypted_credential: dict,
    ) -> tuple[bytes, str, str] | None:
        settings = parse_settings(decrypted_credential)
        async with monday_client(decrypted_credential, self._transport) as client:
            return await read_content(
                client, settings, self._memory, decrypted_credential, provider_item_id
            )

    async def fetch_group_members(
        self, *, group_ids: Sequence[str], decrypted_credential: dict
    ) -> list[GroupMembers]:
        if not group_ids:
            return []
        async with monday_client(decrypted_credential, self._transport) as client:
            return await read_members(client, group_ids)

    async def account_link_values(self, *, decrypted_credential: dict) -> dict[str, str]:
        async with monday_client(decrypted_credential, self._transport) as client:
            return {ACCOUNT_KEY: account_of((await client.ask(OWN_ACCOUNT)).get("me"))}

    async def read_own_account(self, *, decrypted_credential: dict, sign_in: dict) -> str | None:
        async with monday_client(decrypted_credential, self._transport) as client:
            me = (await client.ask(OWN_ACCOUNT)).get("me")
        return own_account(me, account=decrypted_credential.get(ACCOUNT_KEY))

    async def discover_sources(
        self,
        *,
        decrypted_credential: dict,
        query: str | None = None,
        cursor: str | None = None,
        page_size: int = 50,
    ) -> SourcePage:
        async with monday_client(decrypted_credential, self._transport) as client:
            return await list_sources(client, query=query, cursor=cursor, page_size=page_size)
