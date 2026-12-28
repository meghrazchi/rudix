"""GitBook adapter: the pages of the chosen spaces and collections, at their live revision.

GitBook has no list of changes. Every run reads the spaces (with their revision) and the readers
of each; the pages of a space are read only when one of them changed. The full pass and a delta
walk the same way, see ``walker.py``.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any
from uuid import UUID

import httpx

from app.domains.connectors.providers.gitbook import walker
from app.domains.connectors.providers.gitbook.client import GitBookClient, gitbook_client
from app.domains.connectors.providers.gitbook.config import (
    Settings,
    parse_organization,
    parse_settings,
    parse_token,
)
from app.domains.connectors.providers.gitbook.normalizer import (
    Scope,
    document_pages,
    page_text,
    split_item_id,
    title_of,
)
from app.domains.connectors.providers.gitbook.reader import (
    UNREADABLE,
    Audience,
    Catalog,
    audience,
    catalog,
    list_collections,
    list_spaces,
    organization_id,
    page_tree,
    probe_space,
    space_access,
)
from app.domains.connectors.sdk.deletions import is_too_much_missing
from app.domains.connectors.sdk.memory import ScopedMemory
from app.domains.connectors.sdk.models import ExternalSource
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderAdapter,
    DeltaItem,
    DeltaPage,
    Download,
    ItemPage,
    MissingItem,
    SourcePage,
)

Cursor = dict[str, Any]


@dataclass(frozen=True)
class _Run:
    catalog: Catalog
    who: Audience


class GitBookConnectorAdapter(ConnectorProviderAdapter):
    # A space whose page list cannot be read leaves its pages out of the listing.
    listing_may_omit = True
    download_needs_metadata = True

    def __init__(self, *, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._transport = transport
        # What one run read about the organization, so that each call does not ask again.
        self._runs: ScopedMemory[_Run] = ScopedMemory(max_entries=100, ttl_seconds=600)
        # Members and public sites for the downloads that follow a listing.
        self._audiences: ScopedMemory[Audience] = ScopedMemory(max_entries=100, ttl_seconds=60)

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
        if cursor.get("phase") == "done":
            return ItemPage(items=[])
        settings = parse_settings(decrypted_credential, provider_source_id)
        scope = _scope(organization_id, connection_id, external_source_id)
        async with gitbook_client(settings.token, self._transport) as client:
            run = await self._run(client, settings, decrypted_credential, cursor)
            state = cursor
            if cursor.get("phase") != "run" or cursor.get("org") != run.catalog.organization:
                state = self._begin(decrypted_credential, settings, run, {})
            items, _, state = await walker.walk(
                client, scope, settings, run.catalog, run.who, state, page_size
            )
        # A full pass has nothing to say about lost items: it does not list them, and
        # ``find_gone`` confirms them.
        if not state["queue"]:
            walker.check_something_was_read(state)
            state = walker.done(state)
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
        scope = _scope(organization_id, connection_id, external_source_id)
        async with gitbook_client(settings.token, self._transport) as client:
            run = await self._run(client, settings, decrypted_credential, cursor)
            if (
                cursor.get("phase") not in ("run", "done")
                or cursor.get("org") != run.catalog.organization
            ):
                return DeltaPage(full_pass_needed=True)
            state = cursor
            if cursor["phase"] == "done":
                state = self._begin(decrypted_credential, settings, run, cursor["spaces"])
            items, lost, state = await walker.walk(
                client, scope, settings, run.catalog, run.who, state, page_size
            )
        changes = [DeltaItem(item.provider_item_id, item=item) for item in items]
        changes += [DeltaItem(stored, permission_revoked=True) for stored in lost]
        if state["queue"]:
            return DeltaPage(items=changes, next_cursor=state, has_more=True)
        walker.check_something_was_read(state)
        if is_too_much_missing(len(state["gone"]), state["before"]):
            return DeltaPage(items=changes, full_pass_needed=True)
        changes += [DeltaItem(gone, is_deleted=True) for gone in state["gone"]]
        return DeltaPage(items=changes, next_cursor=walker.done(state))

    async def download_file_content(
        self,
        *,
        provider_item_id: str,
        mime_type: str | None,
        decrypted_credential: dict,
        metadata: dict[str, Any] | None = None,
    ) -> tuple[bytes, str, str] | None:
        ids = split_item_id(provider_item_id)
        if ids is None:
            return None
        space_id, page_id = ids
        stored = metadata or {}
        wanted = parse_organization(decrypted_credential)
        async with gitbook_client(parse_token(decrypted_credential), self._transport) as client:
            try:
                page = await client.record(
                    f"/spaces/{space_id}/content/page/{page_id}", {"format": "markdown"}
                )
            except UNREADABLE as exc:
                raise ConnectorContentError("The GitBook page cannot be read any more.") from exc
            if page.get("type") != "document":
                return None
            key = (parse_token(decrypted_credential), wanted)
            who = self._audiences.get(decrypted_credential, key)
            if who is None:
                who = await audience(client, await organization_id(client, wanted))
                self._audiences.put(decrypted_credential, key, who)
            access = await space_access(client, space_id, who)
        text = page_text(page, str(stored.get("path") or ""))
        title = title_of(page, "page")
        name = "".join(c if c.isalnum() or c in " -_" else "_" for c in title)[:100]
        conditional = bool(page.get("condition")) or stored.get("conditional") is not False
        return Download(
            text.encode("utf-8"),
            f"{name}.txt",
            "text/plain",
            access.conditional if conditional else access.pages,
        )

    async def find_gone(
        self,
        *,
        items: Sequence[MissingItem],
        provider_source_id: str | None,
        decrypted_credential: dict,
    ) -> set[str]:
        settings = parse_settings(decrypted_credential, provider_source_id)
        by_space: dict[str, list[tuple[str, str]]] = {}
        gone: set[str] = set()
        for item in items:
            ids = split_item_id(item.provider_item_id)
            if ids is None:
                gone.add(item.provider_item_id)
            else:
                by_space.setdefault(ids[0], []).append((item.provider_item_id, ids[1]))
        async with gitbook_client(settings.token, self._transport) as client:
            known = await catalog(client, settings)
            for space_id, asked in by_space.items():
                if space_id not in known.selected:
                    verdict, _ = await probe_space(client, settings, known, space_id)
                    if verdict in ("lost", "unchosen"):
                        gone |= {stored for stored, _ in asked}
                    if verdict != "live":
                        continue
                try:
                    pages = document_pages(await page_tree(client, space_id), "")
                except UNREADABLE:
                    # Also a list that is too large or malformed: a full pass cannot tell
                    # whether the stored readers are still right. They come back with the list.
                    gone |= {stored for stored, _ in asked}
                    continue
                there = {page.id for page in pages}
                gone |= {stored for stored, page_id in asked if page_id not in there}
        return gone

    async def discover_sources(
        self,
        *,
        decrypted_credential: dict,
        query: str | None = None,
        cursor: str | None = None,
        page_size: int = 50,
    ) -> SourcePage:
        token = parse_token(decrypted_credential)
        wanted = parse_organization(decrypted_credential)
        async with gitbook_client(token, self._transport) as client:
            organization = await organization_id(client, wanted)
            spaces = await list_spaces(client, organization)
            try:
                collections = await list_collections(client, organization)
            except ConnectorPermissionError:
                collections = {}
        text = (query or "").casefold()
        sources = [
            ExternalSource(provider_source_id=f"{kind}:{key}", name=name, source_type=kind)
            for kind, rows in (("collection", collections), ("space", spaces))
            for key, row in rows.items()
            if text in (name := title_of(row, key)).casefold()
        ]
        return SourcePage(sources=sources)

    async def _run(
        self, client: GitBookClient, settings: Settings, credential: dict, cursor: Cursor
    ) -> _Run:
        """The catalog and audience of the running pass, read again when they are forgotten."""
        key = (str(cursor.get("run") or ""), settings)
        found = self._runs.get(credential, key) if cursor.get("phase") == "run" else None
        if found is None:
            known = await catalog(client, settings)
            found = _Run(known, await audience(client, known.organization))
            if cursor.get("phase") == "run":
                self._runs.put(credential, key, found)
        return found

    def _begin(
        self, credential: dict, settings: Settings, run: _Run, previous: dict[str, Any]
    ) -> Cursor:
        state = walker.start(run.catalog, settings, previous)
        self._runs.put(credential, (state["run"], settings), run)
        return state


def _scope(organization_id: str, connection_id: str, external_source_id: str | None) -> Scope:
    return Scope(
        UUID(organization_id),
        UUID(connection_id),
        UUID(external_source_id) if external_source_id else None,
    )
