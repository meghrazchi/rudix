"""The Productboard adapter: the connector contract on top of the walker.

Productboard has no list of changes and no list of deletions, so every run lists everything.
``find_gone`` reads each missing item by id before it is removed.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from typing import Any
from uuid import UUID

import httpx

from app.domains.connectors.providers.productboard.client import (
    ProductboardDeniedError,
    ProductboardMissingError,
    ProductboardRefusedError,
    is_id,
    productboard_client,
)
from app.domains.connectors.providers.productboard.config import NOTE, parse_settings
from app.domains.connectors.providers.productboard.normalizer import Scope
from app.domains.connectors.providers.productboard.reader import Memory, Reader
from app.domains.connectors.providers.productboard.walker import State, walk
from app.domains.connectors.schemas.connectors import NormalizedExternalItem
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorProviderAdapter,
    DeltaItem,
    DeltaPage,
    ItemPage,
    MissingItem,
)

_PATHS = {"entity": "entities", "note": "notes"}


class ProductboardConnectorAdapter(ConnectorProviderAdapter):
    # The pages move while they are read, and a type that is refused now is passed over.
    listing_may_omit = True
    download_needs_metadata = True

    def __init__(self, *, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._transport = transport
        self._memory = Memory()

    @asynccontextmanager
    async def _reader(self, credential: dict[str, Any]) -> AsyncIterator[Reader]:
        settings = parse_settings(credential)
        async with productboard_client(credential, self._transport) as client:
            yield Reader(client, credential, settings, self._memory)

    async def _walk(
        self,
        organization_id: str,
        connection_id: str,
        credential: dict[str, Any],
        cursor: State,
        page_size: int,
    ) -> tuple[list[NormalizedExternalItem], State | None]:
        scope = Scope(UUID(organization_id), UUID(connection_id))
        async with self._reader(credential) as reader:
            documents, following = await walk(reader, scope, cursor, page_size)
        return [document.item for document in documents], following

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
        items, following = await self._walk(
            organization_id, connection_id, decrypted_credential, cursor, page_size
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
        # The first delta gets the cursor of the full pass; it starts at the beginning.
        state = cursor if cursor.get("delta") else {}
        items, following = await self._walk(
            organization_id, connection_id, decrypted_credential, state, page_size
        )
        return DeltaPage(
            items=[DeltaItem(item.provider_item_id, item=item) for item in items],
            next_cursor=None if following is None else {**following, "delta": True},
            has_more=following is not None,
            # Removals show only in a full pass.
            full_pass_needed=following is None,
        )

    async def find_gone(
        self,
        *,
        items: Sequence[MissingItem],
        provider_source_id: str | None,
        decrypted_credential: dict,
    ) -> set[str]:
        gone: set[str] = set()
        async with self._reader(decrypted_credential) as reader:
            # A sign-in that reads nothing must end the run here, not look like deletions.
            await reader.schema(fresh=True)
            for item in items:
                if await self._is_gone(reader, item.provider_item_id):
                    gone.add(item.provider_item_id)
        return gone

    @staticmethod
    async def _is_gone(reader: Reader, provider_item_id: str) -> bool:
        kind, _, item_id = provider_item_id.partition(":")
        if kind not in _PATHS or not is_id(item_id):
            return True
        if kind == NOTE and not reader.settings.include_notes:
            return True
        try:
            row = (await reader.client.get(f"{_PATHS[kind]}/{item_id}")).get("data")
        except (ProductboardMissingError, ProductboardDeniedError):
            # The sign-in works (the types were just read) but may not read this item any more.
            return True
        except ProductboardRefusedError:
            return False
        if not isinstance(row, dict) or row.get("id") != item_id:
            return False
        if kind != NOTE and row.get("type") not in reader.settings.entity_types:
            return True
        return not reader.wanted(row)

    async def download_file_content(
        self,
        *,
        provider_item_id: str,
        mime_type: str | None,
        decrypted_credential: dict,
        metadata: dict[str, Any] | None = None,
    ) -> tuple[bytes, str, str] | None:
        kind, _, item_id = provider_item_id.partition(":")
        if kind not in _PATHS or not is_id(item_id):
            return None
        async with self._reader(decrypted_credential) as reader:
            if kind == NOTE and not reader.settings.include_notes:
                raise ConnectorContentError("Productboard notes are not synced any more.")
            text = reader.kept(provider_item_id, str((metadata or {}).get("text_hash")))
            if text is None:
                row = (await reader.client.get(f"{_PATHS[kind]}/{item_id}")).get("data")
                if not isinstance(row, dict) or row.get("id") != item_id:
                    raise ConnectorContentError("Productboard did not send the item.")
                item_type = NOTE if kind == NOTE else str(row.get("type"))
                # Only the text is used, so it does not matter whose item this is.
                nobody = Scope(UUID(int=0), UUID(int=0))
                text = (await reader.document(nobody, item_type, row)).text
        return text.encode("utf-8"), f"{kind}.txt", "text/plain"
