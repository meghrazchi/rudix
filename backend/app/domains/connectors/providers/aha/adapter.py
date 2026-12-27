"""Aha! adapter: the records of the chosen workspaces.

A cursor is ``{"phase", "scope", ...}``. ``walk`` holds the state of ``walker``, ``confirm``
reads the records that a delta did not find, and ``done`` keeps the ids for the next delta.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any
from uuid import UUID

import httpx

from app.domains.connectors.providers.aha import walker
from app.domains.connectors.providers.aha.client import REFUSED, aha_client
from app.domains.connectors.providers.aha.config import Settings, parse_account, parse_settings
from app.domains.connectors.providers.aha.directory import group_members, workspaces
from app.domains.connectors.providers.aha.normalizer import Scope, record_item, title_of
from app.domains.connectors.providers.aha.records import complete, fetch
from app.domains.connectors.schemas.access import GroupMembers
from app.domains.connectors.schemas.connectors import NormalizedExternalItem
from app.domains.connectors.sdk.content_hash import hash_text
from app.domains.connectors.sdk.deletions import is_too_much_missing
from app.domains.connectors.sdk.memory import ScopedMemory
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorProviderAdapter,
    DeltaItem,
    DeltaPage,
    Download,
    ItemPage,
    MissingItem,
    SourcePage,
)

Cursor = dict[str, Any]


class AhaConnectorAdapter(ConnectorProviderAdapter):
    # Lists are paged by number, so a record can slip past while others are deleted.
    listing_may_omit = True
    # The metadata holds the hash of the listed text, so an older remembered text is not used.
    download_needs_metadata = True

    def __init__(self, *, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._transport = transport
        self._texts: ScopedMemory[tuple[str, str]] = ScopedMemory(max_entries=500)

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
        settings = parse_settings(decrypted_credential, provider_source_id)
        same = cursor.get("scope") == settings.digest()
        if same and cursor.get("phase") == "done":
            return ItemPage(items=[])
        scope = _scope(organization_id, connection_id, external_source_id)
        state = cursor if same and cursor.get("phase") == "walk" else _walk(settings, page_size)
        async with aha_client(settings.account, self._transport) as client:
            found, state = await walker.step(client, state, page_size)
        items = self._items(decrypted_credential, settings, scope, found)
        if walker.finished(state):
            state = _done(settings, state["known"])
        return ItemPage(items=items, next_cursor=state, has_more=True)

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
        settings = parse_settings(decrypted_credential, provider_source_id)
        # Without the ids of the run before, or with other settings, nothing can be compared.
        if cursor.get("scope") != settings.digest():
            return DeltaPage(full_pass_needed=True)
        scope = _scope(organization_id, connection_id, external_source_id)
        state = cursor
        if state["phase"] == "done":
            state = {**_walk(settings, page_size), "before": state["known"]}
        items: list[DeltaItem] = []
        async with aha_client(settings.account, self._transport) as client:
            if state["phase"] == "walk":
                found, state = await walker.step(client, state, page_size)
                items = [
                    DeltaItem(item.provider_item_id, item=item)
                    for item in self._items(decrypted_credential, settings, scope, found)
                ]
                if walker.finished(state):
                    missing = _missing(state)
                    if is_too_much_missing(len(missing), len(state["before"])):
                        return DeltaPage(items=items, full_pass_needed=True)
                    state = {**state, "phase": "confirm", "missing": missing}
            else:
                state = {**state, "known": dict(state["known"]), "missing": list(state["missing"])}
                while state["missing"] and client.requests < walker.STEP_REQUESTS:
                    item_id = state["missing"].pop(0)
                    workspace = state["before"][item_id]
                    if await walker.is_gone(client, settings, item_id, workspace):
                        items.append(DeltaItem(item_id, is_deleted=True))
                    else:
                        state["known"][item_id] = workspace
        if state["phase"] == "confirm" and not state["missing"]:
            return DeltaPage(items=items, next_cursor=_done(settings, state["known"]))
        return DeltaPage(items=items, next_cursor=state, has_more=True)

    def _items(
        self, credential: dict, settings: Settings, scope: Scope, found: walker.Found
    ) -> list[NormalizedExternalItem]:
        items = []
        for kind, record_id, workspace, read in found:
            item = record_item(
                scope,
                settings.account.site,
                kind,
                read.record,
                record_id=record_id,
                workspace=workspace,
                text=read.text,
                access=read.access,
            )
            if credential.get("connection_scope"):
                key = (settings.account.subdomain, item.provider_item_id)
                self._texts.put(credential, key, (read.text, item.title))
            items.append(item)
        return items

    async def download_file_content(
        self,
        *,
        provider_item_id: str,
        mime_type: str | None,
        decrypted_credential: dict,
        metadata: dict[str, Any] | None = None,
    ) -> tuple[bytes, str, str] | None:
        kind, _, record_id = provider_item_id.partition(":")
        settings = parse_settings(decrypted_credential)
        if kind not in settings.kinds or not record_id.isdecimal():
            return None
        listed = (metadata or {}).get("hash")
        if decrypted_credential.get("connection_scope"):
            key = (settings.account.subdomain, provider_item_id)
            kept = self._texts.get(decrypted_credential, key)
            if kept is not None and hash_text(kept[0]) == listed:
                return _file(*kept)
        async with aha_client(settings.account, self._transport) as client:
            try:
                read = await complete(client, kind, await fetch(client, kind, record_id))
            except REFUSED as exc:
                raise ConnectorContentError("The Aha! record cannot be read any more.") from exc
        content, name, mime = _file(read.text, title_of(kind, read.record))
        return Download(content, name, mime, read.access)

    async def find_gone(
        self,
        *,
        items: Sequence[MissingItem],
        provider_source_id: str | None,
        decrypted_credential: dict,
    ) -> set[str]:
        settings = parse_settings(decrypted_credential, provider_source_id)
        host = settings.account.site.removeprefix("https://")
        gone: set[str] = set()
        async with aha_client(settings.account, self._transport) as client:
            for item in items:
                found_at, _, workspace = (item.provider_parent_id or "").partition("/")
                if found_at and found_at != host:
                    gone.add(item.provider_item_id)  # of the account connected before
                    continue
                if await walker.is_gone(client, settings, item.provider_item_id, workspace or None):
                    gone.add(item.provider_item_id)
        return gone

    async def fetch_group_members(
        self,
        *,
        group_ids: Sequence[str],
        decrypted_credential: dict,
    ) -> list[GroupMembers]:
        if not group_ids:
            return []
        async with aha_client(parse_account(decrypted_credential), self._transport) as client:
            return await group_members(client, group_ids)

    async def discover_sources(
        self,
        *,
        decrypted_credential: dict,
        query: str | None = None,
        cursor: str | None = None,
        page_size: int = 50,
    ) -> SourcePage:
        account = parse_account(decrypted_credential)
        async with aha_client(account, self._transport) as client:
            return await workspaces(client, account, query, cursor, page_size)


def _scope(organization_id: str, connection_id: str, external_source_id: str | None) -> Scope:
    return Scope(
        UUID(organization_id),
        UUID(connection_id),
        UUID(external_source_id) if external_source_id else None,
    )


def _walk(settings: Settings, page_size: int) -> Cursor:
    return {"phase": "walk", "scope": settings.digest(), **walker.start(settings, page_size)}


def _done(settings: Settings, known: dict[str, str]) -> Cursor:
    return {"phase": "done", "scope": settings.digest(), "known": known}


def _missing(state: Cursor) -> list[str]:
    """Known before and not found now. Records of a refused list stay known."""
    refused = {(workspace, kind) for workspace, kind in state["refused"]}
    missing = []
    for item_id, workspace in sorted(state["before"].items()):
        if item_id in state["known"]:
            continue
        if (workspace, item_id.partition(":")[0]) in refused:
            state["known"][item_id] = workspace
        else:
            missing.append(item_id)
    return missing


def _file(text: str, title: str) -> tuple[bytes, str, str]:
    name = "".join(c if c.isalnum() or c in " -_" else "_" for c in title)[:100]
    return text.encode("utf-8"), f"{name}.txt", "text/plain"
