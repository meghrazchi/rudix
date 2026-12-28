"""Shortcut adapter: joins settings, client, and listing for the sync engine."""

from __future__ import annotations

from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from typing import Any, ClassVar
from uuid import UUID

import httpx

from app.domains.connectors.providers.shortcut.client import (
    ShortcutClient,
    ShortcutDeniedError,
    ShortcutMissingError,
    ShortcutRefusedError,
    shortcut_client,
)
from app.domains.connectors.providers.shortcut.config import PATHS, Settings, parse_settings
from app.domains.connectors.providers.shortcut.content import read_text
from app.domains.connectors.providers.shortcut.normalizer import Scope, parse_key
from app.domains.connectors.providers.shortcut.walker import walk
from app.domains.connectors.providers.shortcut.workspace import (
    Memory,
    Workspace,
    read_members,
    read_workspace,
)
from app.domains.connectors.schemas.access import GroupMembers
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorProviderAdapter,
    DeltaItem,
    DeltaPage,
    ItemPage,
    MissingItem,
)


class ShortcutConnectorAdapter(ConnectorProviderAdapter):
    # The API is in beta: nothing is removed before a read by id says that it is gone.
    listing_may_omit: ClassVar[bool] = True

    def __init__(self, *, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._transport = transport
        self._memory = Memory(ttl_seconds=300)

    @asynccontextmanager
    async def _open(
        self, credential: dict[str, Any]
    ) -> AsyncIterator[tuple[ShortcutClient, Workspace, Settings]]:
        settings = parse_settings(credential)
        async with shortcut_client(credential, self._transport) as client:
            yield client, await read_workspace(client, self._memory, credential), settings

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
        scope = _scope(organization_id, connection_id, external_source_id)
        async with self._open(decrypted_credential) as (client, workspace, settings):
            items, after = await walk(client, workspace, settings, scope, "full", cursor, page_size)
        return ItemPage(items=items, next_cursor=after, has_more=after is not None)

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
        scope = _scope(organization_id, connection_id, external_source_id)
        async with self._open(decrypted_credential) as (client, workspace, settings):
            items, after = await walk(
                client, workspace, settings, scope, "delta", cursor, page_size
            )
        return DeltaPage(
            items=[DeltaItem(item.provider_item_id, item=item) for item in items],
            next_cursor=after,
            has_more=after is not None,
            # Only a full pass, with the engine's checks, removes what is gone.
            full_pass_needed=after is None,
        )

    async def find_gone(
        self,
        *,
        items: Sequence[MissingItem],
        provider_source_id: str | None,
        decrypted_credential: dict,
    ) -> set[str]:
        gone: set[str] = set()
        there: dict[str, bool] = {}
        # The workspace is asked anew: with an old address every read would say "gone".
        settings = parse_settings(decrypted_credential)
        async with shortcut_client(decrypted_credential, self._transport) as client:
            workspace = await read_workspace(client, Memory(), decrypted_credential)
            for item in items:
                key = parse_key(item.provider_item_id)
                if key is None:
                    continue
                if key.workspace_id != workspace.id or key.kind not in settings.kinds():
                    gone.add(item.provider_item_id)
                    continue
                try:
                    row = await client.entity(f"{workspace.slug}/{PATHS[key.kind]}/{key.number}")
                except ShortcutDeniedError:
                    # The token works (``whoami``) but may not read this any more: nobody keeps it.
                    gone.add(item.provider_item_id)
                except ShortcutMissingError:
                    # In a beta a whole address can move; then every record looks deleted.
                    if key.kind not in there:
                        there[key.kind] = await _has_list(client, workspace, key.kind)
                    if there[key.kind]:
                        gone.add(item.provider_item_id)
                except ShortcutRefusedError:
                    continue
                else:
                    if row.get("archived") is True and not settings.include_archived:
                        gone.add(item.provider_item_id)
        return gone

    async def download_file_content(
        self,
        *,
        provider_item_id: str,
        mime_type: str | None,
        decrypted_credential: dict,
    ) -> tuple[bytes, str, str] | None:
        key = parse_key(provider_item_id)
        if key is None:
            return None
        async with self._open(decrypted_credential) as (client, workspace, _):
            if key.workspace_id != workspace.id:
                raise ConnectorContentError("The item belongs to another Shortcut workspace.")
            text = await read_text(client, workspace, key)
        return text.encode(), f"shortcut-{key.kind}-{key.number}.txt", "text/plain"

    async def fetch_group_members(
        self, *, group_ids: Sequence[str], decrypted_credential: dict
    ) -> list[GroupMembers]:
        async with self._open(decrypted_credential) as (client, workspace, _):
            return await read_members(client, workspace, group_ids)


async def _has_list(client: ShortcutClient, workspace: Workspace, kind: str) -> bool:
    try:
        await client.page(f"{workspace.slug}/{PATHS[kind]}", {"limit": "1"}, None)
    except ShortcutDeniedError:
        return True
    except ShortcutRefusedError:
        return False
    return True


def _scope(organization_id: str, connection_id: str, external_source_id: str | None) -> Scope:
    return Scope(
        UUID(organization_id),
        UUID(connection_id),
        UUID(external_source_id) if external_source_id else None,
    )
