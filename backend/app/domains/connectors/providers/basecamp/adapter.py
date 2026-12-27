"""Basecamp adapter: joins settings, client, and passes for the sync engine.

A delta reads everything too and reports it as changed or new. It cannot name removed items, so
it then asks for a full pass.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
from typing import Any
from uuid import UUID

import httpx

from app.domains.connectors.providers.basecamp.access import members, parse_group
from app.domains.connectors.providers.basecamp.client import basecamp_client
from app.domains.connectors.providers.basecamp.config import (
    Settings,
    parse_settings,
    require_projects,
)
from app.domains.connectors.providers.basecamp.items import (
    Ref,
    file_name,
    is_chosen,
    is_gone,
    parse_item_id,
    read_content,
)
from app.domains.connectors.providers.basecamp.normalizer import Scope
from app.domains.connectors.providers.basecamp.passes import Page, State, read_page
from app.domains.connectors.providers.basecamp.reader import (
    MAX_PEOPLE_PAGES,
    NONE_OPEN,
    open_projects,
)
from app.domains.connectors.providers.basecamp.sources import list_sources
from app.domains.connectors.schemas.access import GroupMembers
from app.domains.connectors.schemas.connectors import NormalizedExternalItem
from app.domains.connectors.sdk.content_hash import hash_text
from app.domains.connectors.sdk.memory import ScopedMemory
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

# Longer texts are read again instead of being kept.
MAX_REMEMBERED_CHARS = 200_000


def _for_project(settings: Settings, account: str, project: str) -> Settings:
    """The settings, or those of the one project when the source itself names it."""
    if settings.projects:
        return settings
    return replace(settings, account=account, projects=(project,))


class BasecampAdapter(ConnectorProviderAdapter):
    # Basecamp pages by number: an item can slip between two pages.
    listing_may_omit = True
    # The metadata holds the hash of the listed text, so an older remembered text is not used.
    download_needs_metadata = True

    def __init__(self, *, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._transport = transport
        # Texts between the listing and the download right after it.
        self._listed: ScopedMemory[Download] = ScopedMemory(max_entries=200)

    async def _page(
        self,
        mode: str,
        *,
        organization_id: str,
        connection_id: str,
        external_source_id: str | None,
        provider_source_id: str | None,
        credential: dict,
        cursor: State,
        page_size: int,
    ) -> Page:
        settings = require_projects(parse_settings(credential, source_id=provider_source_id))
        scope = Scope(
            UUID(organization_id),
            UUID(connection_id),
            UUID(external_source_id) if external_source_id else None,
        )

        def remember(item: NormalizedExternalItem, text: str) -> None:
            if item.access is None or len(text) > MAX_REMEMBERED_CHARS:
                self._listed.pop(credential, item.provider_item_id)
                return
            name = file_name(item.title)
            download = Download(text.encode("utf-8"), name, "text/plain", item.access)
            self._listed.put(credential, item.provider_item_id, download)

        async with basecamp_client(credential, self._transport) as client:
            return await read_page(client, settings, scope, cursor, mode, page_size, remember)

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
        page = await self._page(
            "full",
            organization_id=organization_id,
            connection_id=connection_id,
            external_source_id=external_source_id,
            provider_source_id=provider_source_id,
            credential=decrypted_credential,
            cursor=cursor,
            page_size=page_size,
        )
        return ItemPage(items=page.items, next_cursor=page.state, has_more=page.state is not None)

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
        page = await self._page(
            "delta",
            organization_id=organization_id,
            connection_id=connection_id,
            external_source_id=external_source_id,
            provider_source_id=provider_source_id,
            credential=decrypted_credential,
            cursor=cursor,
            page_size=page_size,
        )
        return DeltaPage(
            items=[DeltaItem(item.provider_item_id, item=item) for item in page.items],
            next_cursor=page.state,
            has_more=page.state is not None,
            full_pass_needed=page.state is None,
        )

    async def find_gone(
        self,
        *,
        items: Sequence[MissingItem],
        provider_source_id: str | None,
        decrypted_credential: dict,
    ) -> set[str]:
        settings = require_projects(
            parse_settings(decrypted_credential, source_id=provider_source_id)
        )
        gone: set[str] = set()
        async with basecamp_client(decrypted_credential, self._transport) as client:
            projects = await open_projects(client, settings)
            if not projects:
                raise ConnectorPermissionError(NONE_OPEN)
            for item in items:
                ref = parse_item_id(item.provider_item_id)
                if ref is None or not is_chosen(ref, settings) or ref.project not in projects:
                    gone.add(item.provider_item_id)
                elif await is_gone(client, settings, ref, projects[ref.project]):
                    gone.add(item.provider_item_id)
        return gone

    async def download_file_content(
        self,
        *,
        provider_item_id: str,
        mime_type: str | None,
        decrypted_credential: dict,
        metadata: dict[str, Any] | None = None,
    ) -> tuple[bytes, str, str] | None:
        ref: Ref | None = parse_item_id(provider_item_id)
        if ref is None:
            return None
        settings = _for_project(parse_settings(decrypted_credential), ref.account, ref.project)
        if not is_chosen(ref, settings):
            return None
        kept = self._listed.pop(decrypted_credential, provider_item_id)
        if kept is not None and hash_text(kept[0].decode()) == (metadata or {}).get("hash"):
            return kept
        async with basecamp_client(decrypted_credential, self._transport) as client:
            project = (await open_projects(client, settings)).get(ref.project)
            if project is None:
                raise ConnectorContentError("The Basecamp project is not open any more.")
            return await read_content(client, settings, ref, project)

    async def fetch_group_members(
        self, *, group_ids: Sequence[str], decrypted_credential: dict
    ) -> list[GroupMembers]:
        settings = parse_settings(decrypted_credential)
        wanted = {group: found for group in group_ids if (found := parse_group(group))}
        if not wanted:
            return []
        if not settings.projects:
            account = next(iter(wanted.values()))[1]
            chosen = tuple(sorted({found[2] for found in wanted.values()}))
            settings = replace(settings, account=account, projects=chosen)
        groups: list[GroupMembers] = []
        async with basecamp_client(decrypted_credential, self._transport) as client:
            projects = await open_projects(client, settings)
            people: dict[str, list[dict] | None] = {}
            for group, (kind, account, project) in wanted.items():
                if account != settings.account or project not in projects:
                    # Removed, archived, or left: nobody keeps access through it.
                    groups.append(GroupMembers(group_id=group, members=()))
                    continue
                if project not in people:
                    try:
                        rows, cut = await client.all_rows(
                            account, f"/projects/{project}/people.json", MAX_PEOPLE_PAGES
                        )
                        people[project] = None if cut else rows
                    except ConnectorContentError:
                        people[project] = None
                on_project = people[project]
                if on_project is not None:
                    groups.append(
                        GroupMembers(group_id=group, members=tuple(members(kind, on_project)))
                    )
        return groups

    async def read_own_account(self, *, decrypted_credential: dict, sign_in: dict) -> str | None:
        account = parse_settings(decrypted_credential).account
        if not account:
            return None
        async with basecamp_client(decrypted_credential, self._transport) as client:
            try:
                person = await client.one(account, "/my/profile.json")
            except (ConnectorContentError, ConnectorPermissionError):
                # Not a person of the connected account.
                return None
        if person.get("personable_type") != "User" or type(person.get("id")) is not int:
            return None
        return str(person["id"])

    async def discover_sources(
        self,
        *,
        decrypted_credential: dict,
        query: str | None = None,
        cursor: str | None = None,
        page_size: int = 50,
    ) -> SourcePage:
        async with basecamp_client(decrypted_credential, self._transport) as client:
            return await list_sources(client, query=query, cursor=cursor)
