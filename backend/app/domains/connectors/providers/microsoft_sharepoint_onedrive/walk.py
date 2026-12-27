"""One pass over several libraries or folders, and the change position of each."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any, NamedTuple
from uuid import UUID

from app.domains.connectors.providers.microsoft_sharepoint_onedrive.discovery import GraphDiscovery
from app.domains.connectors.providers.microsoft_sharepoint_onedrive.drives import GraphDrives
from app.domains.connectors.providers.microsoft_sharepoint_onedrive.scope import (
    Scope,
    split_composite_id,
)
from app.domains.connectors.services.provider_adapter import (
    DeltaPage,
    ItemPage,
)


class _Walk(NamedTuple):
    items: list[Any]
    next_cursor: dict[str, Any] | None = None
    has_more: bool = False
    full_pass_needed: bool = False


class GraphWalk(GraphDrives, GraphDiscovery):
    async def _page_for_site(
        self,
        scope: Scope,
        *,
        access_token: str,
        cursor: dict,
        page_size: int,
        organization_id: UUID,
        connection_id: UUID,
        external_source_id: UUID | None,
        decrypted_credential: dict,
        include_deletions: bool,
    ) -> ItemPage:
        async def read(**target: Any) -> ItemPage:
            return await self._page_for_drive_or_folder(
                access_token=access_token,
                organization_id=organization_id,
                connection_id=connection_id,
                external_source_id=external_source_id,
                decrypted_credential=decrypted_credential,
                include_deletions=include_deletions,
                **target,
            )

        walk = await self._walk(
            scope, read, access_token=access_token, cursor=cursor, page_size=page_size, delta=False
        )
        return ItemPage(items=walk.items, next_cursor=walk.next_cursor, has_more=walk.has_more)

    async def _delta_page_for_site(
        self,
        scope: Scope,
        *,
        access_token: str,
        cursor: dict,
        page_size: int,
        organization_id: UUID,
        connection_id: UUID,
        external_source_id: UUID | None,
        decrypted_credential: dict,
    ) -> DeltaPage:
        async def read(**target: Any) -> DeltaPage:
            return await self._delta_page_for_drive_or_folder(
                access_token=access_token,
                organization_id=organization_id,
                connection_id=connection_id,
                external_source_id=external_source_id,
                decrypted_credential=decrypted_credential,
                **target,
            )

        walk = await self._walk(
            scope, read, access_token=access_token, cursor=cursor, page_size=page_size, delta=True
        )
        return DeltaPage(
            items=walk.items,
            next_cursor=walk.next_cursor,
            has_more=walk.has_more,
            full_pass_needed=walk.full_pass_needed,
        )

    async def _sources_of(self, scope: Scope, access_token: str) -> dict[str, str | None]:
        """Libraries and folders to read, each with the site it was chosen through."""
        found: dict[str, str | None] = {}
        for target in scope.targets or (scope,):
            if target.kind == "site":
                site_id = target.site_id or ""
                drives = await self.discover_site_drives(access_token=access_token, site_id=site_id)
                found.update({drive["provider_source_id"]: site_id for drive in drives})
            else:
                found[target.source_id] = None
        return found

    async def _walk(
        self,
        scope: Scope,
        read: Callable[..., Awaitable[ItemPage | DeltaPage]],
        *,
        access_token: str,
        cursor: dict,
        page_size: int,
        delta: bool,
    ) -> _Walk:
        """One page over several libraries or folders.

        ``links`` in the cursor holds the change position of each source that was read to its
        end. A finished pass leaves a cursor with ``done``, where the next delta starts.
        """
        state = dict(cursor or {})
        links: dict[str, str] = dict(state.get("links") or {})
        if delta and state and "links" not in state:
            # A position from before links were kept: it would never move on.
            return _Walk([], full_pass_needed=True)
        finished = bool(state.get("done"))
        if finished and not delta:
            return _Walk([])
        queue = state.get("drive_queue")
        sites = state.get("sites") or {}
        if finished or not isinstance(queue, list):
            sites = await self._sources_of(scope, access_token)
            queue = list(sites)
            if finished and (not links or set(links) - set(queue)):
                # Another choice, or a library that is gone: only a full pass removes its files.
                return _Walk([], full_pass_needed=True)
            state = {}
        index = int(state.get("drive_index", 0))
        position = state.get("drive_cursor") or {}

        def following(**more: Any) -> dict[str, Any]:
            return {
                "drive_queue": queue,
                "drive_index": index,
                "drive_cursor": {},
                "site_id": scope.site_id,
                "sites": sites,
                "links": links,
                **more,
            }

        collected: list[Any] = []
        while index < len(queue) and len(collected) < page_size:
            source = str(queue[index])
            kind, parts = split_composite_id(source)
            known = {"drive": 1, "folder": 2}.get(kind) if scope.kind == "many" else None
            if (kind != "drive" or not parts) and known != len(parts):
                raise ValueError("site drive queue must contain drive:<drive_id> entries")
            if not position and delta and source in links:
                position = {"next_url": links[source], "done": True}
            page = await read(
                drive_id=parts[0],
                folder_id=parts[1] if kind == "folder" else None,
                site_id=sites.get(source, scope.site_id),
                cursor=position,
                page_size=page_size - len(collected),
            )
            if isinstance(page, DeltaPage) and page.full_pass_needed:
                return _Walk([], full_pass_needed=True)
            collected.extend(page.items)
            position = page.next_cursor or {}
            if position.get("done"):
                links[source] = position["next_url"]
            elif page.has_more:
                return _Walk(collected, following(drive_cursor=position), True)
            index += 1
            position = {}
        if index < len(queue):
            return _Walk(collected, following(), True)
        if queue and set(queue) <= set(links):
            # A full pass ends with an empty page, so that the engine keeps this cursor.
            return _Walk(collected, following(done=True), not delta)
        return _Walk(collected)
