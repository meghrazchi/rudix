"""The Wrike adapter: the connector contract on top of the walker."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from typing import Any

import httpx

from app.domains.connectors.providers.wrike import download
from app.domains.connectors.providers.wrike.client import WrikeClient
from app.domains.connectors.providers.wrike.config import WrikeSettings, is_id
from app.domains.connectors.providers.wrike.documents import TaskReader
from app.domains.connectors.providers.wrike.gone import GoneCheck
from app.domains.connectors.providers.wrike.members import read_members
from app.domains.connectors.providers.wrike.reader import Scope, read_scope
from app.domains.connectors.providers.wrike.sources import list_sources
from app.domains.connectors.providers.wrike.walker import (
    Changes,
    FullPassNeeded,
    Walker,
    is_between_runs,
)
from app.domains.connectors.schemas.access import GroupMembers
from app.domains.connectors.sdk.content_hash import hash_text
from app.domains.connectors.sdk.memory import ScopedMemory
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderAdapter,
    DeltaItem,
    DeltaPage,
    ItemPage,
    MissingItem,
    SourcePage,
)

# Longer texts are read again instead of being kept.
MAX_REMEMBERED_CHARS = 200_000


def _utc_now() -> datetime:
    return datetime.now(UTC)


class WrikeAdapter(ConnectorProviderAdapter):
    # A task that moves or goes while a list is paged can be passed over.
    listing_may_omit = True
    download_needs_metadata = True

    def __init__(
        self,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        now: Callable[[], datetime] = _utc_now,
    ) -> None:
        self._transport = transport
        self._now = now
        # Texts between the listing and the download right after it, with their hash.
        self._texts: ScopedMemory[tuple[str, str]] = ScopedMemory(max_entries=200)
        # Folders and people: for the pages of one run, and briefly for reads outside of one.
        self._scopes: ScopedMemory[Scope] = ScopedMemory(max_entries=8, ttl_seconds=600)
        self._recent: ScopedMemory[Scope] = ScopedMemory(max_entries=8, ttl_seconds=60)

    def _client(self, credential: dict) -> WrikeClient:
        return WrikeClient(credential, transport=self._transport)

    @staticmethod
    async def _scope(
        memory: ScopedMemory[Scope],
        key: tuple[str, str],
        client: WrikeClient,
        settings: WrikeSettings,
        credential: dict,
    ) -> Scope:
        scope = memory.get(credential, key)
        if scope is None:
            scope = await read_scope(client, settings)
            memory.put(credential, key, scope)
        return scope

    def _remember(self, credential: dict) -> Callable[[str, str, str], None]:
        def remember(item_id: str, digest: str, text: str) -> None:
            if len(text) <= MAX_REMEMBERED_CHARS:
                self._texts.put(credential, item_id, (digest, text))

        return remember

    async def _next_page(
        self,
        *,
        organization_id: str,
        provider_source_id: str | None,
        credential: dict,
        cursor: dict,
        page_size: int,
    ) -> Changes:
        settings = WrikeSettings.load(credential, provider_source_id)
        async with self._client(credential) as client:
            run = cursor.get("run")
            if run is None:
                scope = await read_scope(client, settings)
            else:
                # Only what this run read: an older run on this worker must not count.
                key = (settings.fingerprint(client.host), str(run.get("started")))
                scope = await self._scope(self._scopes, key, client, settings, credential)
            walker = Walker(
                client,
                settings,
                scope,
                organization_id=organization_id,
                page_size=page_size,
                now=self._now(),
                remember=self._remember(credential),
            )
            page = await walker.next_page(cursor)
        if run is None and not page.finished:
            started = str(page.cursor["run"]["started"])
            self._scopes.put(credential, (page.cursor["config"], started), scope)
        return page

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
        """Full pass. It ends with an empty page, because the engine keeps the cursor of the
        last request: that one then holds what the first delta needs."""
        if is_between_runs(cursor):
            return ItemPage(items=[])
        try:
            page = await self._next_page(
                organization_id=organization_id,
                provider_source_id=provider_source_id,
                credential=decrypted_credential,
                cursor=cursor,
                page_size=page_size,
            )
        except FullPassNeeded:
            raise ConnectorContentError(
                "The Wrike settings changed during the sync; the next sync starts again"
            ) from None
        items = [item for item in page.items.values() if item is not None]
        return ItemPage(items=items, next_cursor=page.cursor, has_more=True)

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
        if "since" not in cursor:
            return DeltaPage(full_pass_needed=True)
        try:
            page = await self._next_page(
                organization_id=organization_id,
                provider_source_id=provider_source_id,
                credential=decrypted_credential,
                cursor=cursor,
                page_size=page_size,
            )
        except FullPassNeeded:
            return DeltaPage(full_pass_needed=True)
        return DeltaPage(
            items=[
                DeltaItem(provider_item_id=item_id, is_deleted=item is None, item=item)
                for item_id, item in page.items.items()
            ],
            next_cursor=page.cursor,
            has_more=not page.finished,
        )

    async def find_gone(
        self,
        *,
        items: Sequence[MissingItem],
        provider_source_id: str | None,
        decrypted_credential: dict,
    ) -> set[str]:
        settings = WrikeSettings.load(decrypted_credential, provider_source_id)
        async with self._client(decrypted_credential) as client:
            key = (settings.fingerprint(client.host), "gone")
            scope = await self._scope(self._recent, key, client, settings, decrypted_credential)
            check = GoneCheck(client, settings, scope)
            return {item.provider_item_id for item in items if await check.is_gone(item)}

    async def download_file_content(
        self,
        *,
        provider_item_id: str,
        mime_type: str | None,
        decrypted_credential: dict,
        metadata: dict[str, Any] | None = None,
    ) -> tuple[bytes, str, str] | None:
        kind, _, item_id = provider_item_id.partition(":")
        if kind not in {"task", "project", "attachment"} or not is_id(item_id):
            return None
        remembered = self._texts.pop(decrypted_credential, provider_item_id)
        if remembered is not None:
            digest, text = remembered
            # Never a text from before the listing that asks for it.
            if digest == (metadata or {}).get("text_sha") == hash_text(text):
                return text.encode("utf-8"), f"{kind}.txt", "text/plain"
        settings = WrikeSettings.load(decrypted_credential, None)
        try:
            async with self._client(decrypted_credential) as client:
                key = (settings.fingerprint(client.host), "download")
                scope = await self._scope(self._recent, key, client, settings, decrypted_credential)
                if kind == "project":
                    return await download.read_project(client, scope, item_id)
                remember = self._remember(decrypted_credential)
                tasks = TaskReader(client, settings, scope, "", remember)
                if kind == "task":
                    return await download.read_task(tasks, item_id)
                return await download.read_attachment(tasks, item_id)
        except ConnectorPermissionError:
            raise ConnectorContentError("A Wrike item could not be read any more") from None

    async def fetch_group_members(
        self, *, group_ids: Sequence[str], decrypted_credential: dict
    ) -> list[GroupMembers]:
        async with self._client(decrypted_credential) as client:
            return await read_members(client, group_ids)

    async def discover_sources(
        self,
        *,
        decrypted_credential: dict,
        query: str | None = None,
        cursor: str | None = None,
        page_size: int = 50,
    ) -> SourcePage:
        async with self._client(decrypted_credential) as client:
            return await list_sources(client, query=query, cursor=cursor, page_size=page_size)
