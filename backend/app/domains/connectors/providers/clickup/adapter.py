"""The ClickUp adapter: the connector contract on top of the walker and the lookups."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from typing import Any

import httpx

from app.domains.connectors.providers.clickup import api, lookup
from app.domains.connectors.providers.clickup.access import MEMBERS_PREFIX, full_members, people
from app.domains.connectors.providers.clickup.client import ClickUpClient
from app.domains.connectors.providers.clickup.config import ClickUpSettings, is_id
from app.domains.connectors.providers.clickup.docs_reader import Tree
from app.domains.connectors.providers.clickup.walker import (
    Changes,
    FullPassNeeded,
    Walker,
    full_pass_is_due,
    is_between_runs,
)
from app.domains.connectors.schemas.access import GroupMembers
from app.domains.connectors.sdk.memory import ScopedMemory
from app.domains.connectors.sdk.models import ExternalSource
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


class ClickUpAdapter(ConnectorProviderAdapter):
    # The task list is paged by number, so a deletion during a run can hide a live task.
    listing_may_omit = True

    def __init__(
        self,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        now: Callable[[], datetime] = _utc_now,
    ) -> None:
        self._transport = transport
        self._now = now
        # Texts between the listing and the download right after it.
        self._texts: ScopedMemory[str] = ScopedMemory(max_entries=200)
        # Folders and Lists of the chosen Spaces, to place Docs.
        self._places: ScopedMemory[Tree] = ScopedMemory(max_entries=20, ttl_seconds=300)

    def _client(self, credential: dict) -> ClickUpClient:
        return ClickUpClient(str(credential.get("access_token") or ""), transport=self._transport)

    async def _next_page(
        self,
        organization_id: str,
        provider_source_id: str | None,
        credential: dict,
        cursor: dict,
        page_size: int,
    ) -> Changes:
        settings = ClickUpSettings.load(credential, provider_source_id)

        def remember(item_id: str, text: str) -> None:
            if len(text) <= MAX_REMEMBERED_CHARS:
                self._texts.put(credential, item_id, text)
            else:
                self._texts.pop(credential, item_id)

        def places(spaces: list[str]) -> Tree | None:
            return self._places.get(credential, tuple(spaces))

        def keep_places(spaces: list[str], found: Tree) -> None:
            self._places.put(credential, tuple(spaces), found)

        async with self._client(credential) as client:
            walker = Walker(
                client,
                settings,
                organization_id=organization_id,
                page_size=page_size,
                now=self._now(),
                remember=remember,
                places=places,
                keep_places=keep_places,
            )
            return await walker.next_page(cursor)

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
                organization_id, provider_source_id, decrypted_credential, cursor, page_size
            )
        except FullPassNeeded:
            raise ConnectorContentError(
                "The ClickUp settings changed during the sync; the next sync starts again."
            ) from None
        return ItemPage(items=page.items, next_cursor=page.cursor, has_more=True)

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
        """Changed tasks and pages. Deletions, moves, and sharing wait for a full pass, which
        the last page asks for when the one before is too old."""
        try:
            page = await self._next_page(
                organization_id, provider_source_id, decrypted_credential, cursor, page_size
            )
        except FullPassNeeded:
            return DeltaPage(full_pass_needed=True)
        return DeltaPage(
            items=[DeltaItem(item.provider_item_id, item=item) for item in page.items],
            next_cursor=page.cursor,
            has_more=not page.finished,
            full_pass_needed=page.finished and full_pass_is_due(page.cursor, self._now()),
        )

    async def find_gone(
        self,
        *,
        items: Sequence[MissingItem],
        provider_source_id: str | None,
        decrypted_credential: dict,
    ) -> set[str]:
        settings = ClickUpSettings.load(decrypted_credential, provider_source_id)
        async with self._client(decrypted_credential) as client:
            return await lookup.find_gone(client, settings, items)

    async def download_file_content(
        self, *, provider_item_id: str, mime_type: str | None, decrypted_credential: dict
    ) -> tuple[bytes, str, str] | None:
        ref = lookup.parse_ref(provider_item_id)
        if ref is None:
            return None
        text = self._texts.pop(decrypted_credential, provider_item_id)
        if text is not None:
            return text.encode("utf-8"), f"{ref.kind}.txt", "text/plain"
        settings = ClickUpSettings.load(decrypted_credential, None)
        async with self._client(decrypted_credential) as client:
            try:
                return await lookup.read_content(client, settings, ref)
            except ConnectorPermissionError:
                raise ConnectorContentError("A ClickUp item can no longer be read.") from None

    async def fetch_group_members(
        self, *, group_ids: Sequence[str], decrypted_credential: dict
    ) -> list[GroupMembers]:
        """The full members of a Workspace. Left out when ClickUp does not tell the roles."""
        async with self._client(decrypted_credential) as client:
            teams = await api.workspaces(client)
        groups: list[GroupMembers] = []
        for group_id in group_ids:
            workspace = group_id.removeprefix(MEMBERS_PREFIX)
            if workspace == group_id or not is_id(workspace):
                continue
            if workspace not in teams:
                groups.append(GroupMembers(group_id=group_id))
                continue
            members = full_members(people(teams[workspace].get("members")))
            if members is not None:
                groups.append(GroupMembers(group_id=group_id, members=tuple(members)))
        return groups

    async def discover_sources(
        self,
        *,
        decrypted_credential: dict,
        query: str | None = None,
        cursor: str | None = None,
        page_size: int = 50,
    ) -> SourcePage:
        """The Spaces of the allowed Workspaces, one Workspace per page. The administrator
        chooses; Spaces of two Workspaces are refused when the sync starts."""
        wanted = (query or "").strip().lower()
        async with self._client(decrypted_credential) as client:
            teams = await api.workspaces(client)
            if not teams:
                return SourcePage()
            order = sorted(teams)
            workspace = cursor or order[0]
            if workspace not in teams:
                raise ConnectorContentError("The place in the list of Spaces is not valid.")
            listed = await api.spaces(client, workspace)
        following = order[order.index(workspace) + 1 :]
        name = str(teams[workspace].get("name") or "").strip() or "Workspace"
        sources = [
            _source(space, workspace, name, several=len(teams) > 1)
            for space in listed
            if wanted in str(space.get("name") or "").lower()
        ]
        return SourcePage(sources=sources, next_cursor=following[0] if following else None)


def _source(
    space: dict[str, Any], workspace: str, workspace_name: str, *, several: bool
) -> ExternalSource:
    space_id = api.id_of(space)
    title = str(space.get("name") or "").strip() or "Untitled Space"
    return ExternalSource(
        provider_source_id=f"{workspace}:{space_id}",
        name=f"{title} ({workspace_name})" if several else title,
        source_type="space",
        url=f"https://app.clickup.com/{workspace}/v/s/{space_id}",
        parent_provider_source_id=workspace,
        metadata={"workspace": workspace_name, "private": space.get("private") is True},
    )
