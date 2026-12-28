"""Zoho CRM adapter: deals, accounts, leads, and solutions with their notes (read only).

The full listing follows the time of the last change and is no inventory Zoho vouches for, so
``find_gone`` asks for every missing record by id.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Sequence
from typing import Any, ClassVar

import httpx

from app.domains.connectors.providers.zoho_crm.access import group_members
from app.domains.connectors.providers.zoho_crm.client import ZohoClient, ZohoNotFoundError
from app.domains.connectors.providers.zoho_crm.config import ZohoConfig
from app.domains.connectors.providers.zoho_crm.facts import Facts, is_readable, load_facts
from app.domains.connectors.providers.zoho_crm.normalizer import (
    BY_KIND,
    is_live,
    record_id,
)
from app.domains.connectors.providers.zoho_crm.passes import FindIndex, delta_page, full_page
from app.domains.connectors.providers.zoho_crm.reader import IDS_PER_CALL, NoteIndex, Reader
from app.domains.connectors.schemas.access import GroupMembers
from app.domains.connectors.sdk.memory import ScopedMemory
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderAdapter,
    DeltaPage,
    Download,
    ItemPage,
    MissingItem,
)


class ZohoCrmConnectorAdapter(ConnectorProviderAdapter):
    listing_may_omit: ClassVar[bool] = True
    download_needs_metadata: ClassVar[bool] = True

    def __init__(
        self,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        sleep: Callable[[float], Awaitable[None]] | None = None,
    ) -> None:
        self._transport = transport
        self._sleep = sleep
        self._facts: ScopedMemory[Facts] = ScopedMemory(max_entries=200, ttl_seconds=300)
        self._indexes: ScopedMemory[NoteIndex] = ScopedMemory(max_entries=5, ttl_seconds=6 * 3600)
        self._texts: ScopedMemory[str] = ScopedMemory(max_entries=2000)

    async def _reader(self, credential: dict[str, Any], **ids: Any) -> Reader:
        config = ZohoConfig.parse(credential)
        client = ZohoClient(
            config.origin, config.token, transport=self._transport, sleep=self._sleep
        )
        facts = self._facts.get(credential, config.memory_key)
        if facts is None:
            facts = await load_facts(client, config)
            self._facts.put(credential, config.memory_key, facts)
        return Reader(client, config, facts, **ids)

    async def _listing_reader(self, credential: dict[str, Any], **ids: Any) -> Reader:
        reader = await self._reader(credential, **ids)
        if not reader.facts.columns:
            raise ConnectorPermissionError("Zoho CRM shows none of the chosen modules")
        return reader

    def _find_index(self, credential: dict[str, Any], reader: Reader) -> FindIndex:
        def find(started: str) -> NoteIndex:
            # Notes written after the start of the run are found by the changes that follow.
            key = (reader.facts.org, started)
            index = self._indexes.get(credential, key) or NoteIndex()
            self._indexes.put(credential, key, index)
            return index

        return find

    def _after(self, credential: dict[str, Any], reader: Reader, cursor: dict, more: bool) -> None:
        for key, text in reader.texts.items():
            self._texts.put(credential, key, text)
        if not more:
            self._indexes.pop(credential, (reader.facts.org, str(cursor.get("started"))))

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
        reader = await self._listing_reader(
            decrypted_credential,
            organization_id=organization_id,
            connection_id=connection_id,
            external_source_id=external_source_id,
        )
        find = self._find_index(decrypted_credential, reader)
        page = await full_page(reader, cursor, page_size, find)
        self._after(decrypted_credential, reader, cursor, page.has_more)
        return page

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
        reader = await self._listing_reader(
            decrypted_credential,
            organization_id=organization_id,
            connection_id=connection_id,
            external_source_id=external_source_id,
        )
        find = self._find_index(decrypted_credential, reader)
        page = await delta_page(reader, cursor, page_size, find)
        self._after(decrypted_credential, reader, cursor, page.has_more)
        return page

    async def find_gone(
        self,
        *,
        items: Sequence[MissingItem],
        provider_source_id: str | None,
        decrypted_credential: dict,
    ) -> set[str]:
        """Deleted, converted, or no longer chosen. A refused question keeps the items."""
        reader = await self._reader(decrypted_credential)
        gone: set[str] = set()
        asked: dict[str, dict[str, str]] = {}
        for item in items:
            kind, _, value = item.provider_item_id.partition(":")
            module, key = BY_KIND.get(kind), record_id(value)
            if module is None or key is None or module not in reader.config.modules:
                gone.add(item.provider_item_id)
            elif module in reader.facts.columns:
                asked.setdefault(module, {})[key] = item.provider_item_id
        for module, wanted in asked.items():
            keys = sorted(wanted)
            for start in range(0, len(keys), IDS_PER_CALL):
                for key in await _missing(reader, module, keys[start : start + IDS_PER_CALL]):
                    gone.add(wanted[key])
        return gone

    async def fetch_group_members(
        self, *, group_ids: Sequence[str], decrypted_credential: dict
    ) -> list[GroupMembers]:
        """People and rights that cannot be read fail the call; nobody is guessed."""
        if not group_ids:
            return []
        people = (await self._reader(decrypted_credential)).facts.people
        return [group_members(group_id, people) for group_id in group_ids]

    async def download_file_content(
        self,
        *,
        provider_item_id: str,
        mime_type: str | None,
        decrypted_credential: dict,
        metadata: dict[str, Any] | None = None,
    ) -> tuple[bytes, str, str] | None:
        """The text of the listing, or, when it is not remembered, the record read again with
        the readers it has now."""
        kind, _, value = provider_item_id.partition(":")
        module, key = BY_KIND.get(kind), record_id(value)
        if module is None or key is None:
            return None
        name = f"{kind}-{key}.txt"
        listed = (provider_item_id, str((metadata or {}).get("text")))
        text = self._texts.pop(decrypted_credential, listed)
        if text is not None:
            return text.encode("utf-8"), name, "text/plain"
        reader = await self._reader(decrypted_credential)
        if module not in reader.facts.columns:
            raise ConnectorContentError("Zoho CRM does not show this kind of record now")
        row = (await reader.by_ids(module, [key])).get(key)
        if row is None or not is_live(row):
            return None
        text = await reader.text(module, row)
        return Download(text.encode("utf-8"), name, "text/plain", reader.access(module, row))


async def _missing(reader: Reader, module: str, keys: list[str]) -> list[str]:
    """Which of the records are not there. A list that Zoho refuses is halved until only the
    record it refuses is left. That one goes when Zoho denies it or does not know it; after
    another answer it is kept, as is everything there is no time for."""
    if reader.out_of_time:
        return []
    try:
        found = await reader.by_ids(module, keys, only_ids=True)
    except (ConnectorPermissionError, ConnectorContentError) as exc:
        if not await is_readable(reader.client, module):
            return []  # the whole module is refused, which says nothing about one record
        if len(keys) == 1:
            return keys if isinstance(exc, ConnectorPermissionError | ZohoNotFoundError) else []
        half = len(keys) // 2
        first = await _missing(reader, module, keys[:half])
        return first + await _missing(reader, module, keys[half:])
    return [key for key in keys if key not in found or not is_live(found[key])]
