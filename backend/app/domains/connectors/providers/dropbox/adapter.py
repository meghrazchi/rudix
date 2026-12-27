"""Dropbox adapter. The full pass and the changes are the same page-by-page read."""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Sequence
from typing import Any
from urllib.parse import quote

import httpx

from app.domains.connectors.providers.dropbox import sharing
from app.domains.connectors.providers.dropbox.config import parse_config, require_folders
from app.domains.connectors.providers.dropbox.normalizer import require
from app.domains.connectors.providers.dropbox.session import open_session, signed_in
from app.domains.connectors.providers.dropbox.state import DONE, SyncState
from app.domains.connectors.providers.dropbox.walker import Walker
from app.domains.connectors.schemas.access import GroupMembers
from app.domains.connectors.sdk.models import ExternalSource
from app.domains.connectors.services.provider_adapter import (
    ConnectorPermissionError,
    ConnectorProviderAdapter,
    ConnectorProviderUnavailableError,
    ConnectorRateLimitError,
    DeltaItem,
    DeltaPage,
    ItemPage,
    SourcePage,
)


class DropboxAdapter(ConnectorProviderAdapter):
    def __init__(self, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._transport = transport
        self._access: sharing.AccessCache = OrderedDict()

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
        config = require_folders(parse_config(decrypted_credential, source_id=provider_source_id))
        async with open_session(decrypted_credential, config, self._transport) as session:
            walker = Walker(
                session,
                self._access,
                organization_id=organization_id,
                connection_id=connection_id,
            )
            state = SyncState.from_cursor(cursor) or walker.new_state(full=True)
            if walker.outdated(state):
                walker.restart(state)
            # The last request of a full pass is empty, so that its cursor, which the
            # engine keeps for the next run, holds the whole index.
            if state.phase == DONE:
                return ItemPage(items=[])
            items = await walker.step(state, page_size)
        return ItemPage(items=items, next_cursor=state.to_cursor(), has_more=True)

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
        config = require_folders(parse_config(decrypted_credential, source_id=provider_source_id))
        async with open_session(decrypted_credential, config, self._transport) as session:
            walker = Walker(
                session,
                self._access,
                organization_id=organization_id,
                connection_id=connection_id,
            )
            state = SyncState.from_cursor(cursor) or walker.new_state(full=False)
            if state.phase == DONE:
                await walker.begin_delta(state)
            elif walker.outdated(state):
                walker.restart(state)
            items = await walker.step(state, page_size)
        changes = [DeltaItem(provider_item_id=i.provider_item_id, item=i) for i in items]
        finished = state.phase == DONE
        if finished:
            # Only now is it certain that a missing item did not just move.
            changes += [DeltaItem(provider_item_id=i, is_deleted=True) for i in sorted(state.gone)]
            state.gone = set()
        return DeltaPage(items=changes, next_cursor=state.to_cursor(), has_more=not finished)

    async def download_file_content(
        self,
        *,
        provider_item_id: str,
        mime_type: str | None,
        decrypted_credential: dict,
    ) -> tuple[bytes, str, str] | None:
        config = parse_config(decrypted_credential)
        async with open_session(decrypted_credential, config, self._transport) as session:
            answer = await session.client.download(provider_item_id, config.max_bytes)
        if answer is None:
            return None
        content, name = answer
        resolved = config.mime_for(name)
        return (content, name, resolved) if resolved else None

    async def fetch_group_members(
        self,
        *,
        group_ids: Sequence[str],
        decrypted_credential: dict,
    ) -> list[GroupMembers]:
        """A personal connection may not read groups: their items then stay closed."""
        config = parse_config(decrypted_credential)
        found: list[GroupMembers] = []
        if not config.team_linked_app or not group_ids:
            return found
        try:
            async with signed_in(decrypted_credential, self._transport, team=False) as client:
                for group_id in group_ids:
                    try:
                        found.append(await sharing.group_members(client, group_id))
                    except ConnectorPermissionError:
                        continue
        except (ConnectorRateLimitError, ConnectorProviderUnavailableError):
            # Unread groups keep their stored members.
            pass
        return found

    async def discover_sources(
        self,
        *,
        decrypted_credential: dict,
        query: str | None = None,
        cursor: str | None = None,
        page_size: int = 50,
    ) -> SourcePage:
        """Top-level folders. A folder id stays valid when the folder is renamed."""
        config = parse_config(decrypted_credential)
        async with open_session(decrypted_credential, config, self._transport) as session:
            if cursor:
                answer = await session.client.rpc("files/list_folder/continue", {"cursor": cursor})
            else:
                answer = await session.client.rpc(
                    "files/list_folder",
                    {"path": "", "recursive": False, "limit": min(max(page_size, 1), 2000)},
                )
        wanted = (query or "").strip().lower()
        sources = [
            _source(entry)
            for entry in answer.get("entries") or []
            if entry.get(".tag") == "folder" and wanted in str(entry.get("name", "")).lower()
        ]
        next_cursor = str(answer.get("cursor") or "") if answer.get("has_more") else None
        return SourcePage(sources=sources, next_cursor=next_cursor or None)


def _source(entry: dict[str, Any]) -> ExternalSource:
    path = str(entry.get("path_display") or "")
    return ExternalSource(
        provider_source_id=require(entry, "id"),
        name=require(entry, "name"),
        source_type="folder",
        url=f"https://www.dropbox.com/home{quote(path)}",
    )
