"""Egnyte adapter: a walk over the chosen folders, then only what the events name."""

from __future__ import annotations

import hashlib
import time
from collections.abc import AsyncIterator, Callable, Sequence
from contextlib import asynccontextmanager
from typing import Any
from urllib.parse import quote

import httpx

from app.domains.connectors.providers.egnyte.access import Directory
from app.domains.connectors.providers.egnyte.client import EgnyteClient
from app.domains.connectors.providers.egnyte.config import (
    EgnyteConfig,
    parse_config,
    require_folders,
)
from app.domains.connectors.providers.egnyte.normalizer import (
    FILE,
    is_shared,
    require,
    require_id,
)
from app.domains.connectors.providers.egnyte.people import KEPT_SECONDS, People
from app.domains.connectors.providers.egnyte.state import SyncState
from app.domains.connectors.providers.egnyte.walker import PAGE, Walker
from app.domains.connectors.schemas.access import GroupMembers, ItemAccess
from app.domains.connectors.sdk.memory import ScopedMemory
from app.domains.connectors.sdk.models import ExternalSource
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderAdapter,
    ConnectorProviderUnavailableError,
    DeltaPage,
    Download,
    ItemPage,
    SourcePage,
)


class EgnyteConnectorAdapter(ConnectorProviderAdapter):
    # The checksum the listing gave tells whether the text changed since then.
    download_needs_metadata = True

    def __init__(
        self,
        transport: httpx.AsyncBaseTransport | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._transport = transport
        self._clock = clock
        self._directories: ScopedMemory[Directory] = ScopedMemory(
            max_entries=100, ttl_seconds=KEPT_SECONDS, clock=clock
        )

    @asynccontextmanager
    async def _open(
        self, credential: dict[str, Any], config: EgnyteConfig
    ) -> AsyncIterator[tuple[EgnyteClient, People]]:
        token = str(credential.get("access_token") or "")
        if not token:
            raise ConnectorAuthError("Egnyte is not connected")
        async with EgnyteClient(config, token, self._transport) as client:
            yield client, People(client, self._directories, credential, self._clock)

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
        state = SyncState.from_cursor(cursor)
        # The last request of a full pass reads nothing, so that its cursor, which the engine
        # keeps for the next run, holds the event position and the paths of the folders.
        if state and state.done and state.config == config.fingerprint():
            return ItemPage(items=[])
        async with self._open(decrypted_credential, config) as (client, people):
            walker = Walker(
                client,
                config,
                people,
                organization_id=organization_id,
                connection_id=connection_id,
            )
            if state is None or state.config != config.fingerprint():
                state = await walker.new_state()
            changes = await walker.list_step(state)
        if state.done and not state.paths:
            # Not taken for "everything was deleted": that would empty the source.
            raise ConnectorPermissionError(
                "Egnyte has none of the chosen folders any more; choose the folders again"
            )
        items = [change.item for change in changes if change.item is not None]
        files = sum(item.provider_item_id.startswith(FILE) for item in items)
        state.files += files
        state.folders += len(items) - files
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
        state = SyncState.from_cursor(cursor)
        if state is None or state.config != config.fingerprint():
            # Nothing is known about these settings: read everything.
            return DeltaPage(full_pass_needed=True)
        if state.done:
            state.begin_changes()
        async with self._open(decrypted_credential, config) as (client, people):
            walker = Walker(
                client,
                config,
                people,
                organization_id=organization_id,
                connection_id=connection_id,
            )
            if state.reading:
                changes = await walker.read_events(state)
            else:
                changes = await walker.list_step(state)
        return DeltaPage(
            items=changes,
            next_cursor=state.to_cursor(),
            has_more=not state.done,
            full_pass_needed=state.done and state.stale,
        )

    async def download_file_content(
        self,
        *,
        provider_item_id: str,
        mime_type: str | None,
        decrypted_credential: dict,
        metadata: dict[str, Any] | None = None,
    ) -> tuple[bytes, str, str] | None:
        if not provider_item_id.startswith(FILE):
            return None
        config = parse_config(decrypted_credential)
        file_id = provider_item_id.removeprefix(FILE)
        known = metadata or {}
        async with self._open(decrypted_credential, config) as (client, people):
            content = await client.download(file_id, config.max_bytes)
            if content is None:
                return None
            checksum, name = str(known.get("sha512") or ""), str(known.get("name") or "")
            mime = config.mime_for(name)
            if mime and hashlib.sha512(content).hexdigest() == checksum.lower():
                # The text the listing saw, so the readers of the listing may have it.
                return content, name, mime
            return await self._changed(client, people, config, file_id, content)

    @staticmethod
    async def _changed(
        client: EgnyteClient, people: People, config: EgnyteConfig, file_id: str, content: bytes
    ) -> Download | None:
        """Another text than listed: it goes only to those who can read the file now."""
        try:
            entry = await client.require(f"/pubapi/v1/fs/ids/file/{quote(file_id, safe='')}")
            if not is_shared(require(entry, "path")):
                raise ConnectorContentError("The Egnyte file is no longer in a shared folder")
            name = require(entry, "name")
            folder_id = require_id(entry, "parent_id")
        except ConnectorPermissionError as exc:
            raise ConnectorContentError("The Egnyte file cannot be read") from exc
        mime = config.mime_for(name)
        if mime is None:
            return None
        try:
            folder = await client.require(
                f"/pubapi/v1/fs/ids/folder/{folder_id}", {"perms": "true"}
            )
        except ConnectorPermissionError:
            access = ItemAccess.unknown()
        else:
            access = await people.folder_access(folder.get("permissions"))
        return Download(content, name, mime, access)

    async def fetch_group_members(
        self, *, group_ids: Sequence[str], decrypted_credential: dict
    ) -> list[GroupMembers]:
        if not group_ids:
            return []
        config = parse_config(decrypted_credential)
        async with self._open(decrypted_credential, config) as (_, people):
            return await people.group_members(group_ids)

    async def discover_sources(
        self,
        *,
        decrypted_credential: dict,
        query: str | None = None,
        cursor: str | None = None,
        page_size: int = 50,
    ) -> SourcePage:
        """The folders directly below /Shared. An id stays valid when the folder is renamed."""
        config = parse_config(decrypted_credential)
        offset = int(cursor) if cursor and cursor.isdecimal() else 0
        wanted = (query or "").strip().casefold()
        async with self._open(decrypted_credential, config) as (client, _):
            if not offset and not wanted:
                # Only administrators can read users. Better to hear it now than after setup.
                await client.require("/pubapi/v2/users", {"startIndex": 1, "count": 1})
            answer = await client.require(
                "/pubapi/v1/fs/Shared",
                {
                    "list_content": "true",
                    "count": min(max(page_size, 1), PAGE),
                    "offset": offset,
                    "sort_by": "name",
                    "sort_direction": "ascending",
                },
            )
        folders, files = answer.get("folders") or [], answer.get("files") or []
        total = answer.get("total_count")
        if type(total) is not int:
            raise ConnectorProviderUnavailableError("Egnyte sent no total_count")
        sources = [
            ExternalSource(
                provider_source_id=require_id(folder, "folder_id"),
                name=require(folder, "name"),
                source_type="folder",
                url=f"{config.base_url}/navigate/folder/{folder['folder_id']}",
            )
            for folder in folders
            if wanted in str(folder.get("name", "")).casefold()
        ]
        received = len(folders) + len(files)
        following = offset + received
        more = received > 0 and following < total
        return SourcePage(sources=sources, next_cursor=str(following) if more else None)
