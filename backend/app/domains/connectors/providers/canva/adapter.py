"""Canva adapter.

Cursor of a pass: see ``walker.py``. Between passes: ``{phase: "done", cfg, seen}``, the designs
of the last pass with their signatures. A delta compares its own walk with them.
"""

from __future__ import annotations

import copy
from typing import Any
from uuid import UUID

import httpx

from app.domains.connectors.providers.canva.client import CanvaClient
from app.domains.connectors.providers.canva.config import (
    CanvaConfig,
    is_canva_id,
    max_bytes,
    parse_config,
)
from app.domains.connectors.providers.canva.discovery import find_sources
from app.domains.connectors.providers.canva.export import export_design
from app.domains.connectors.providers.canva.normalizer import SyncScope
from app.domains.connectors.providers.canva.walker import Walk, is_finished, new_state
from app.domains.connectors.sdk.deletions import is_too_much_missing
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorProviderAdapter,
    DeltaItem,
    DeltaPage,
    ItemPage,
    SourcePage,
)


def _done(state: dict[str, Any]) -> dict[str, Any]:
    return {"phase": "done", "cfg": state["cfg"], "seen": state["seen"]}


def _scope(organization_id: str, connection_id: str, external_source_id: str | None) -> SyncScope:
    return SyncScope(
        organization_id=UUID(organization_id),
        connection_id=UUID(connection_id),
        external_source_id=UUID(external_source_id) if external_source_id else None,
    )


class CanvaConnectorAdapter(ConnectorProviderAdapter):
    def __init__(self, *, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._transport = transport

    def _client(self, credential: dict[str, Any]) -> CanvaClient:
        return CanvaClient(str(credential.get("access_token") or ""), transport=self._transport)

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
        config = parse_config(decrypted_credential, provider_source_id)
        if cursor and cursor.get("cfg") != config.fingerprint():
            raise ConnectorContentError(
                "The Canva settings changed during the sync. The next one uses the new settings."
            )
        if cursor.get("phase") == "done":
            # The engine keeps the cursor of the last request: this one names what was seen.
            return ItemPage(items=[])
        state = copy.deepcopy(cursor) if cursor else new_state("full", config)
        scope = _scope(organization_id, connection_id, external_source_id)
        items = await self._step(decrypted_credential, config, scope, state, page_size)
        following = _done(state) if is_finished(state) else state
        return ItemPage(items=items, next_cursor=following, has_more=True)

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
        config = parse_config(decrypted_credential, provider_source_id)
        phase = cursor.get("phase")
        if cursor.get("cfg") != config.fingerprint() or phase not in ("done", "delta"):
            return DeltaPage(full_pass_needed=True)
        if phase == "done":
            state = new_state("delta", config)
            state["known"] = dict(cursor["seen"])
        else:
            state = copy.deepcopy(cursor)
        scope = _scope(organization_id, connection_id, external_source_id)
        found = await self._step(decrypted_credential, config, scope, state, page_size)
        items = [DeltaItem(item.provider_item_id, item=item) for item in found]
        if not is_finished(state):
            return DeltaPage(items=items, next_cursor=state, has_more=True)
        known: dict[str, str] = state["known"]
        missing = sorted(set(known).difference(state["seen"]))
        if is_too_much_missing(len(missing), len(known)):
            return DeltaPage(items=items, full_pass_needed=True)
        items.extend(DeltaItem(design_id, is_deleted=True) for design_id in missing)
        return DeltaPage(items=items, next_cursor=_done(state))

    async def _step(
        self,
        credential: dict[str, Any],
        config: CanvaConfig,
        scope: SyncScope,
        state: dict[str, Any],
        page_size: int,
    ) -> list[Any]:
        async with self._client(credential) as client:
            return await Walk(client, config, scope, state).step(page_size)

    async def download_file_content(
        self,
        *,
        provider_item_id: str,
        mime_type: str | None,
        decrypted_credential: dict,
    ) -> tuple[bytes, str, str] | None:
        if not is_canva_id(provider_item_id):
            return None
        limit = max_bytes(decrypted_credential)
        async with self._client(decrypted_credential) as client:
            return await export_design(client, provider_item_id, limit)

    async def discover_sources(
        self,
        *,
        decrypted_credential: dict,
        query: str | None = None,
        cursor: str | None = None,
        page_size: int = 50,
    ) -> SourcePage:
        async with self._client(decrypted_credential) as client:
            return await find_sources(client, query, cursor, page_size)
