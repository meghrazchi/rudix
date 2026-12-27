"""Pipedrive adapter.

Lists of records use the v2 API (deals, organizations); leads, notes, files, users, and
``permittedUsers`` exist in v1 only and are not among the v1 endpoints Pipedrive retired.
Offset lists can skip a row when another one is removed, so a full pass is no inventory:
``find_gone`` reads each missing item by id.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Sequence
from typing import Any, ClassVar

import httpx

from app.domains.connectors.providers.pipedrive.access import group_members
from app.domains.connectors.providers.pipedrive.client import PipedriveClient
from app.domains.connectors.providers.pipedrive.config import PipedriveConfig
from app.domains.connectors.providers.pipedrive.normalizer import (
    KINDS,
    file_mime,
    file_name,
    record_id,
)
from app.domains.connectors.providers.pipedrive.passes import delta_page, full_page
from app.domains.connectors.providers.pipedrive.reader import Reader
from app.domains.connectors.schemas.access import GroupMembers
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderAdapter,
    DeltaPage,
    Download,
    ItemPage,
    MissingItem,
)


class PipedriveConnectorAdapter(ConnectorProviderAdapter):
    listing_may_omit: ClassVar[bool] = True

    def __init__(
        self,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        sleep: Callable[[float], Awaitable[None]] | None = None,
    ) -> None:
        self._transport = transport
        self._sleep = sleep

    def _reader(self, credential: dict[str, Any], **ids: Any) -> Reader:
        config = PipedriveConfig.parse(credential)
        client = PipedriveClient(
            config.origin, config.token, transport=self._transport, sleep=self._sleep
        )
        return Reader(client, config, **ids)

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
        reader = self._reader(
            decrypted_credential,
            organization_id=organization_id,
            connection_id=connection_id,
            external_source_id=external_source_id,
        )
        return await full_page(reader, cursor, page_size)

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
        reader = self._reader(
            decrypted_credential,
            organization_id=organization_id,
            connection_id=connection_id,
            external_source_id=external_source_id,
        )
        return await delta_page(reader, cursor, page_size)

    async def find_gone(
        self,
        *,
        items: Sequence[MissingItem],
        provider_source_id: str | None,
        decrypted_credential: dict,
    ) -> set[str]:
        """Deleted, hidden from the connected person, or no longer chosen."""
        reader = self._reader(decrypted_credential)
        gone: set[str] = set()
        for item in items:
            kind, _, value = item.provider_item_id.partition(":")
            key = record_id(kind, value)
            if key is None or (kind != "file" and f"{kind}s" not in reader.config.objects):
                gone.add(item.provider_item_id)
                continue
            try:
                if kind == "file":
                    row = await reader.file_row(key)
                    there = row is not None and await reader.live_links(row) is not None
                else:
                    there = await reader.record(kind, key) is not None
            except ConnectorPermissionError:
                there = False
            except ConnectorContentError:
                continue  # not readable now, so not known to be gone
            if not there:
                gone.add(item.provider_item_id)
        return gone

    async def fetch_group_members(
        self, *, group_ids: Sequence[str], decrypted_credential: dict
    ) -> list[GroupMembers]:
        """Active users only; a list of users that cannot be read fails the call."""
        if not group_ids:
            return []
        directory = await self._reader(decrypted_credential).directory()
        return [group_members(group_id, directory) for group_id in group_ids]

    async def download_file_content(
        self,
        *,
        provider_item_id: str,
        mime_type: str | None,
        decrypted_credential: dict,
    ) -> tuple[bytes, str, str] | None:
        """Reads the item again, so the text carries the readers it has now."""
        kind, _, value = provider_item_id.partition(":")
        key = record_id(kind, value)
        if key is None or kind not in (*KINDS.values(), "file"):
            return None
        # The ids of the items are not stored; only text and readers are used here.
        nobody = "00000000-0000-0000-0000-000000000000"
        reader = self._reader(decrypted_credential, organization_id=nobody, connection_id=nobody)
        if kind == "file":
            row = await reader.file_row(key)
            links = await reader.live_links(row) if row is not None else None
            if row is None or links is None:
                return None
            access = await reader.access(links)
            content = await reader.client.download(int(key))
            return Download(content, file_name(row), str(file_mime(row)), access)
        row = await reader.record(kind, key)
        if row is None:
            return None
        item, text = await reader.build_record(kind, row)
        assert item.access is not None
        return Download(text.encode("utf-8"), f"{kind}-{key}.txt", "text/plain", item.access)
