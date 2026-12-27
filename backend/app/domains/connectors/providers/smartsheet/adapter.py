"""Smartsheet adapter: joins settings, client, and passes for the sync engine."""

from __future__ import annotations

import re
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from typing import Any
from uuid import UUID

import httpx

from app.domains.connectors.providers.smartsheet.access import member
from app.domains.connectors.providers.smartsheet.client import (
    SmartsheetClient,
    SmartsheetNoAccessError,
    SmartsheetNotFoundError,
    entries,
    smartsheet_client,
)
from app.domains.connectors.providers.smartsheet.config import (
    ID_PATTERN,
    Settings,
    parse_settings,
    require_sources,
)
from app.domains.connectors.providers.smartsheet.normalizer import Scope
from app.domains.connectors.providers.smartsheet.passes import delta_page, full_page
from app.domains.connectors.providers.smartsheet.reader import (
    Listed,
    chosen_sheets,
    file_type,
    is_usable,
    read_access,
    read_sheet,
)
from app.domains.connectors.providers.smartsheet.sources import list_sources
from app.domains.connectors.schemas.access import GroupMembers, ItemAccess
from app.domains.connectors.sdk.memory import ScopedMemory
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorProviderAdapter,
    DeltaPage,
    Download,
    ItemPage,
    SourcePage,
)

# Text of listed items until it is stored; the access only when it was read again.
_Texts = ScopedMemory[tuple[str, str, ItemAccess | None]]
_ITEM_ID = re.compile(rf"(sheet|rows|file):({ID_PATTERN})(?::({ID_PATTERN}))?")
# Only needed to build items again for their text.
_NOBODY = UUID(int=0)


def _content(title: str, text: str, access: ItemAccess | None) -> tuple[bytes, str, str]:
    name = "".join(c if c.isalnum() or c in " -_" else "_" for c in title)[:100]
    data = text.encode("utf-8")
    if access is None:
        return data, f"{name}.txt", "text/plain"
    return Download(data, f"{name}.txt", "text/plain", access)


class SmartsheetConnectorAdapter(ConnectorProviderAdapter):
    def __init__(self, *, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._transport = transport
        self._texts: _Texts = ScopedMemory(max_entries=5000)

    @asynccontextmanager
    async def _walk(
        self,
        organization_id: str,
        connection_id: str,
        external_source_id: str | None,
        provider_source_id: str | None,
        credential: dict,
    ) -> AsyncIterator[tuple[Any, Any]]:
        """The two reads a pass needs: the chosen sheets, and one sheet."""
        settings = require_sources(parse_settings(credential, source_id=provider_source_id))
        scope = Scope(
            UUID(organization_id),
            UUID(connection_id),
            UUID(external_source_id) if external_source_id else None,
        )
        async with smartsheet_client(credential, self._transport) as client:

            async def chosen() -> list[str]:
                return await chosen_sheets(client, settings)

            async def read(sheet_id: str) -> Listed | None:
                listed = await read_sheet(client, settings, scope, sheet_id)
                self._keep(credential, listed or [], again=False)
                return listed

            yield chosen, read

    def _keep(self, credential: dict, listed: Listed, *, again: bool) -> None:
        for item, text in listed:
            if text is not None:
                access = item.access if again else None
                self._texts.put(credential, item.provider_item_id, (item.title, text, access))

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
        """One sheet is one page, however many items it has."""
        async with self._walk(
            organization_id,
            connection_id,
            external_source_id,
            provider_source_id,
            decrypted_credential,
        ) as (chosen, read):
            return await full_page(cursor, chosen, read)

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
        async with self._walk(
            organization_id,
            connection_id,
            external_source_id,
            provider_source_id,
            decrypted_credential,
        ) as (chosen, read):
            return await delta_page(cursor, chosen, read)

    async def download_file_content(
        self,
        *,
        provider_item_id: str,
        mime_type: str | None,
        decrypted_credential: dict,
    ) -> tuple[bytes, str, str] | None:
        match = _ITEM_ID.fullmatch(provider_item_id)
        if match is None:
            return None
        kind, sheet_id, part = match.groups()
        if kind != "file" and (kept := self._texts.pop(decrypted_credential, provider_item_id)):
            return _content(*kept)
        settings = parse_settings(decrypted_credential)
        async with smartsheet_client(decrypted_credential, self._transport) as client:
            try:
                if kind == "file":
                    if part is None:
                        return None
                    return await self._file(client, settings, sheet_id, part)
                scope = Scope(_NOBODY, _NOBODY, None)
                listed = await read_sheet(client, settings, scope, sheet_id)
            except (SmartsheetNotFoundError, SmartsheetNoAccessError) as exc:
                raise ConnectorContentError("The Smartsheet item cannot be read.") from exc
        self._keep(decrypted_credential, listed or [], again=True)
        if kept := self._texts.pop(decrypted_credential, provider_item_id):
            return _content(*kept)
        raise ConnectorContentError("The Smartsheet item no longer exists.")

    async def _file(
        self, client: SmartsheetClient, settings: Settings, sheet_id: str, attachment_id: str
    ) -> tuple[bytes, str, str] | None:
        attachment = await client.get(f"/sheets/{sheet_id}/attachments/{attachment_id}")
        if not is_usable(attachment, settings):
            return None
        # The address is valid for a short time only, so it is used right away.
        content = await client.download(attachment.get("url"), settings.max_bytes)
        if content is None:
            return None
        name = str(attachment["name"])
        mime = str(file_type(name))
        return Download(content, name, mime, await read_access(client, sheet_id))

    async def fetch_group_members(
        self, *, group_ids: Sequence[str], decrypted_credential: dict
    ) -> list[GroupMembers]:
        if not group_ids:
            return []
        result = []
        async with smartsheet_client(decrypted_credential, self._transport) as client:
            for group_id in group_ids:
                if re.fullmatch(ID_PATTERN, group_id) is None:
                    continue
                try:
                    listed = entries(await client.get(f"/groups/{group_id}"), "members")
                except SmartsheetNotFoundError:
                    listed = []  # a deleted group: nobody keeps access through it
                except SmartsheetNoAccessError:
                    continue
                people = tuple(person for entry in listed if (person := member(entry)))
                result.append(GroupMembers(group_id=group_id, members=people))
        return result

    async def discover_sources(
        self,
        *,
        decrypted_credential: dict,
        query: str | None = None,
        cursor: str | None = None,
        page_size: int = 50,
    ) -> SourcePage:
        async with smartsheet_client(decrypted_credential, self._transport) as client:
            return await list_sources(client, query=query, cursor=cursor, page_size=page_size)
