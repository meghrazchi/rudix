"""Figma adapter.

Cursor of a pass: see ``walk.py``. Between passes: ``{phase: "done", cfg, seen}``, the ids of the
folders and files of the last pass. A delta compares its own walk with them.
"""

from __future__ import annotations

import copy
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import httpx

from app.domains.connectors.providers.figma.client import FigmaClient
from app.domains.connectors.providers.figma.config import (
    FigmaConfig,
    is_file_key,
    parse_config,
)
from app.domains.connectors.providers.figma.discovery import find_sources
from app.domains.connectors.providers.figma.documents import (
    PageMemory,
    comments_text,
    file_text,
    read_comments,
)
from app.domains.connectors.providers.figma.normalizer import SyncScope, comments_id, file_name
from app.domains.connectors.providers.figma.walk import (
    CommentMemory,
    Walk,
    is_finished,
    new_state,
)
from app.domains.connectors.sdk.memory import ScopedMemory
from app.domains.connectors.services.provider_adapter import (
    ConnectorProviderAdapter,
    ConnectorProviderUnavailableError,
    DeltaItem,
    DeltaPage,
    ItemPage,
    SourcePage,
)

# A delta that misses this many files and folders, and at least half, asks for a full pass:
# the engine then checks twice before it removes that much.
_MANY = 20


def _done(state: dict[str, Any]) -> dict[str, Any]:
    return {"phase": "done", "cfg": state["cfg"], "seen": state["seen"]}


class FigmaConnectorAdapter(ConnectorProviderAdapter):
    def __init__(self, *, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._transport = transport
        self._comments: CommentMemory = ScopedMemory(max_entries=5000, ttl_seconds=3600)
        self._pages: PageMemory = ScopedMemory(max_entries=100, ttl_seconds=3600)

    def _client(self, credential: dict[str, Any]) -> FigmaClient:
        return FigmaClient(str(credential.get("access_token") or ""), transport=self._transport)

    @asynccontextmanager
    async def _walk(
        self,
        config: FigmaConfig,
        state: dict[str, Any],
        *,
        organization_id: str,
        connection_id: str,
        external_source_id: str | None,
        credential: dict[str, Any],
        known: frozenset[str] | None = None,
    ) -> AsyncIterator[Walk]:
        scope = SyncScope(
            organization_id=UUID(organization_id),
            connection_id=UUID(connection_id),
            external_source_id=UUID(external_source_id) if external_source_id else None,
        )
        async with self._client(credential) as client:
            yield Walk(client, config, scope, self._comments, credential, state, known)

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
            raise ConnectorProviderUnavailableError(
                "The Figma settings changed during the sync. The next one uses the new settings."
            )
        if cursor.get("phase") == "done":
            # The engine keeps the cursor of the last request: this one names what was seen.
            return ItemPage(items=[])
        state = (
            copy.deepcopy(cursor)
            if cursor
            else new_state("full", config, datetime.now(UTC).isoformat())
        )
        async with self._walk(
            config,
            state,
            organization_id=organization_id,
            connection_id=connection_id,
            external_source_id=external_source_id,
            credential=decrypted_credential,
        ) as walk:
            step = await walk.step(page_size)
        following = _done(state) if is_finished(state) else state
        return ItemPage(items=step.items, next_cursor=following, has_more=True)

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
            state = new_state("delta", config, datetime.now(UTC).isoformat())
            state["known"] = list(cursor["seen"])
        else:
            state = copy.deepcopy(cursor)
        known = frozenset(state["known"])
        async with self._walk(
            config,
            state,
            organization_id=organization_id,
            connection_id=connection_id,
            external_source_id=external_source_id,
            credential=decrypted_credential,
            known=known,
        ) as walk:
            step = await walk.step(page_size)
        items = [
            *(DeltaItem(item.provider_item_id, item=item) for item in step.items),
            *(DeltaItem(item_id, is_deleted=True) for item_id in step.gone),
        ]
        if not is_finished(state):
            return DeltaPage(items=items, next_cursor=state, has_more=True)
        missing = sorted(known.difference(state["seen"]))
        if len(missing) >= _MANY and len(missing) * 2 >= len(known):
            return DeltaPage(items=items, full_pass_needed=True)
        for item_id in missing:
            items.append(DeltaItem(item_id, is_deleted=True))
            kind, _, key = item_id.partition(":")
            if kind == "file":
                items.append(DeltaItem(comments_id(key), is_deleted=True))
        return DeltaPage(items=items, next_cursor=_done(state))

    async def download_file_content(
        self,
        *,
        provider_item_id: str,
        mime_type: str | None,
        decrypted_credential: dict,
    ) -> tuple[bytes, str, str] | None:
        kind, _, key = provider_item_id.partition(":")
        if kind not in ("file", "comments") or not is_file_key(key):
            return None
        async with self._client(decrypted_credential) as client:
            if kind == "file":
                text = await file_text(
                    client, key, memory=self._pages, credential=decrypted_credential
                )
            else:
                comments = await read_comments(client, key)
                if not comments:
                    return None
                # The list of comments does not name the file.
                data = await client.get(f"/v1/files/{key}/meta")
                file = data.get("file")
                name = file_name(file if isinstance(file, dict) else {})
                text = comments_text(name, comments)
        return text.encode(), f"{kind}-{key}.txt", "text/plain"

    async def discover_sources(
        self,
        *,
        decrypted_credential: dict,
        query: str | None = None,
        cursor: str | None = None,
        page_size: int = 50,
    ) -> SourcePage:
        async with self._client(decrypted_credential) as client:
            return SourcePage(sources=await find_sources(client, decrypted_credential, query))
