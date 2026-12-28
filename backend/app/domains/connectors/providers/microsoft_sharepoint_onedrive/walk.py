"""One pass over all chosen libraries and folders, and the change position of each."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from app.domains.connectors.providers.microsoft_sharepoint_onedrive.discovery import GraphDiscovery
from app.domains.connectors.providers.microsoft_sharepoint_onedrive.drives import (
    GraphDrives,
    Reading,
)
from app.domains.connectors.providers.microsoft_sharepoint_onedrive.http import (
    GraphNotFoundError,
    ResyncRequiredError,
)
from app.domains.connectors.providers.microsoft_sharepoint_onedrive.scope import (
    Scope,
    split_composite_id,
)
from app.domains.connectors.providers.microsoft_sharepoint_onedrive.watch import AccessWatch
from app.domains.connectors.services.provider_adapter import (
    ConnectorPermissionError,
    DeltaItem,
    DeltaPage,
)

# A position without this number is from before readers were read: its files need a full pass.
CURSOR_VERSION = 2
# Keeps one call short when many libraries have nothing new.
SOURCES_PER_CALL = 15
REFUSED = (ConnectorPermissionError, GraphNotFoundError)


@dataclass
class _Position:
    """The cursor. ``links`` holds the change position of each source read to its end."""

    queue: list[str] | None = None
    index: int = 0
    next_url: str = ""
    # Source -> the site it was chosen through.
    sites: dict[str, str | None] = field(default_factory=dict)
    links: dict[str, str] = field(default_factory=dict)
    access: dict[str, Any] = field(default_factory=dict)
    refused: list[str] = field(default_factory=list)
    started: str = ""
    since: str = ""

    @classmethod
    def load(cls, cursor: dict[str, Any]) -> _Position:
        queue = cursor.get("drive_queue")
        return cls(
            queue=list(queue) if isinstance(queue, list) else None,
            index=int(cursor.get("drive_index") or 0),
            next_url=str((cursor.get("drive_cursor") or {}).get("next_url") or ""),
            sites=dict(cursor.get("sites") or {}),
            links=dict(cursor.get("links") or {}),
            access=dict(cursor.get("access") or {}),
            refused=list(cursor.get("refused") or []),
            started=str(cursor.get("started") or ""),
            since=str(cursor.get("since") or ""),
        )

    def dump(self, *, done: bool = False) -> dict[str, Any]:
        cursor: dict[str, Any] = {
            "version": CURSOR_VERSION,
            "drive_queue": self.queue,
            "drive_index": self.index,
            "drive_cursor": {"next_url": self.next_url} if self.next_url else {},
            "sites": self.sites,
            "links": self.links,
            "access": self.access,
            "refused": self.refused,
            "started": self.started,
            "since": self.since,
        }
        return {**cursor, "done": True} if done else cursor


class GraphWalk(GraphDrives, GraphDiscovery):
    async def _sources_of(self, scope: Scope, access_token: str) -> tuple[dict[str, Any], int]:
        """Libraries and folders to read, each with the site it was chosen through, and how
        many sites this account may not open."""
        found: dict[str, Any] = {}
        refused = 0
        for target in scope.targets or (scope,):
            if target.kind != "site":
                found.setdefault(target.source_id, None)
                continue
            site_id = target.site_id or ""
            try:
                drives = await self.discover_site_drives(access_token=access_token, site_id=site_id)
            except REFUSED:
                refused += 1
                continue
            found.update({drive["provider_source_id"]: site_id for drive in drives})
        return found, refused

    async def _walk(
        self, scope: Scope, reading: Reading, *, cursor: dict[str, Any], page_size: int, delta: bool
    ) -> DeltaPage:
        """One page over several libraries or folders.

        A finished pass leaves a cursor with ``done``, where the next delta starts. A source
        this account may not open is left out; what is stored of it is then checked by id.
        """
        finished = bool(cursor.get("done"))
        if finished and not delta:
            return DeltaPage()
        if cursor.get("version") != CURSOR_VERSION:
            if delta and cursor:
                return DeltaPage(full_pass_needed=True)
            cursor = {}
        at = _Position.load(cursor)
        if finished or at.queue is None:
            sites, refused_sites = await self._sources_of(scope, reading.access_token)
            if finished and (not at.links or set(at.links) - set(sites)):
                # Another choice, or a library that is gone: only a full pass removes its files.
                return DeltaPage(full_pass_needed=True)
            if refused_sites and not sites:
                raise ConnectorPermissionError("Microsoft Graph gives no access to any chosen site")
            at = _Position(
                queue=list(sites),
                sites=sites,
                links=at.links,
                access=at.access,
                started=datetime.now(UTC).isoformat(),
                since=at.started,
            )
        return await self._read_on(at, reading, page_size=page_size, delta=delta)

    async def _read_on(
        self, at: _Position, reading: Reading, *, page_size: int, delta: bool
    ) -> DeltaPage:
        queue = at.queue or []
        collected: list[DeltaItem] = []
        read = 0
        while at.index < len(queue) and len(collected) < page_size and read < SOURCES_PER_CALL:
            read += 1
            source = queue[at.index]
            known = delta and source in at.links
            watch = AccessWatch.load(at.access.get(source) if known or at.next_url else None)
            drive_id, folder_id = _place(source)
            try:
                part = await self._read_part(
                    reading,
                    drive_id=drive_id,
                    folder_id=folder_id,
                    site_id=at.sites.get(source),
                    url=at.next_url or (at.links[source] if known else ""),
                    page_size=page_size - len(collected),
                    watch=watch,
                    since=datetime.fromisoformat(at.since) if known else None,
                )
                changed = known and (
                    part.readers_changed
                    or (not part.next_url and await self._readers_changed(reading, drive_id, watch))
                )
            except ResyncRequiredError:
                if not known:
                    raise
                return DeltaPage(items=collected, full_pass_needed=True)
            except REFUSED:
                if known:
                    return DeltaPage(items=collected, full_pass_needed=True)
                at.refused.append(source)
                at.index, at.next_url = at.index + 1, ""
                continue
            collected.extend(part.items)
            if changed:
                return DeltaPage(items=collected, full_pass_needed=True)
            at.access[source] = watch.dump()
            at.next_url = part.next_url
            if part.next_url:
                return DeltaPage(items=collected, next_cursor=at.dump(), has_more=True)
            if part.delta_url:
                at.links[source] = part.delta_url
            at.index += 1
        if at.index < len(queue):
            return DeltaPage(items=collected, next_cursor=at.dump(), has_more=True)
        if queue and set(queue) <= set(at.refused):
            raise ConnectorPermissionError("Microsoft Graph gives no access to any chosen source")
        if at.links and set(queue) <= {*at.links, *at.refused}:
            # A full pass ends with an empty page, so that the engine keeps this cursor.
            return DeltaPage(items=collected, next_cursor=at.dump(done=True), has_more=not delta)
        return DeltaPage(items=collected)


def _place(source: str) -> tuple[str, str | None]:
    """Drive and folder of ``drive:<id>`` or ``folder:<drive>:<id>``."""
    kind, parts = split_composite_id(source)
    if len(parts) != {"drive": 1, "folder": 2}.get(kind):
        raise ValueError("a source must be drive:<drive_id> or folder:<drive_id>:<folder_id>")
    return parts[0], parts[1] if kind == "folder" else None
