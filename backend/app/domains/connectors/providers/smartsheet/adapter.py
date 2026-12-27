"""Smartsheet adapter: joins settings, client, and passes for the sync engine."""

from __future__ import annotations

import re
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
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
from app.domains.connectors.providers.smartsheet.passes import Source, delta_page, full_page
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
_NOBODY = Scope(UUID(int=0), UUID(int=0), None)
# A sheet with more items than this, or than a page, is held as a whole for a while: one read
# then serves its next pages and all of its texts.
_MANY_ITEMS = 1000
MAX_HELD_SHEETS = 3
MAX_HELD_CHARS = 40_000_000


def _content(title: str, text: str, access: ItemAccess | None) -> tuple[bytes, str, str]:
    name = "".join(c if c.isalnum() or c in " -_" else "_" for c in title)[:100]
    data = text.encode("utf-8")
    if access is None:
        return data, f"{name}.txt", "text/plain"
    return Download(data, f"{name}.txt", "text/plain", access)


def _text_of(listed: Listed, item_id: str) -> tuple[bytes, str, str] | None:
    for item, text in listed:
        if item.provider_item_id == item_id and text is not None:
            return _content(item.title, text, item.access)
    return None


class SmartsheetConnectorAdapter(ConnectorProviderAdapter):
    def __init__(self, *, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._transport = transport
        self._texts: _Texts = ScopedMemory(max_entries=5000)
        self._sheets: ScopedMemory[tuple[Scope, Listed]] = ScopedMemory(max_entries=MAX_HELD_SHEETS)

    @asynccontextmanager
    async def _walk(
        self,
        organization_id: str,
        connection_id: str,
        external_source_id: str | None,
        provider_source_id: str | None,
        credential: dict,
        page_size: int,
    ) -> AsyncIterator[Source]:
        settings = require_sources(parse_settings(credential, source_id=provider_source_id))
        scope = Scope(
            UUID(organization_id),
            UUID(connection_id),
            UUID(external_source_id) if external_source_id else None,
        )
        async with smartsheet_client(credential, self._transport) as client:

            async def chosen() -> tuple[list[str], bool]:
                return await chosen_sheets(client, settings)

            async def read(sheet_id: str, goes_on: bool) -> Listed | None:
                held = self._sheets.get(credential, sheet_id) if goes_on else None
                if held is not None and held[0] == scope:
                    return held[1]
                listed = await read_sheet(client, settings, scope, sheet_id)
                self._hold(credential, sheet_id, scope, listed or [], more_than=size)
                return listed

            def keep(part: Listed) -> None:
                self._keep(credential, part, again=False)

            size = max(1, page_size)
            yield Source(chosen, read, keep, size)

    def _hold(
        self, credential: dict, sheet_id: str, scope: Scope, listed: Listed, *, more_than: int
    ) -> None:
        chars = sum(len(text or "") for _, text in listed)
        if len(listed) > more_than and chars <= MAX_HELD_CHARS:
            self._sheets.put(credential, sheet_id, (scope, listed))
        else:
            self._sheets.pop(credential, sheet_id)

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
        async with self._walk(
            organization_id,
            connection_id,
            external_source_id,
            provider_source_id,
            decrypted_credential,
            page_size,
        ) as source:
            return await full_page(cursor, source)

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
            page_size,
        ) as source:
            return await delta_page(cursor, source)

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
        held = self._sheets.get(decrypted_credential, sheet_id) if kind != "file" else None
        if held is not None and (found := _text_of(held[1], provider_item_id)):
            return found
        settings = parse_settings(decrypted_credential)
        async with smartsheet_client(decrypted_credential, self._transport) as client:
            try:
                if kind == "file":
                    if part is None:
                        return None
                    return await self._file(client, settings, sheet_id, part)
                listed = await read_sheet(client, settings, _NOBODY, sheet_id) or []
            except (SmartsheetNotFoundError, SmartsheetNoAccessError) as exc:
                raise ConnectorContentError("The Smartsheet item cannot be read.") from exc
        found = _text_of(listed, provider_item_id)
        if found is None:
            raise ConnectorContentError("The Smartsheet item no longer exists.")
        if len(listed) <= _MANY_ITEMS:
            others = [entry for entry in listed if entry[0].provider_item_id != provider_item_id]
            self._keep(decrypted_credential, others, again=True)
        self._hold(decrypted_credential, sheet_id, _NOBODY, listed, more_than=_MANY_ITEMS)
        return found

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
