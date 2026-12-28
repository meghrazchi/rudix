"""The list an admin chooses from: OneDrive, and sites by name, each with its libraries."""

from __future__ import annotations

import json
from typing import Any

from app.domains.connectors.providers.microsoft_sharepoint_onedrive.discovery import GraphDiscovery
from app.domains.connectors.providers.microsoft_sharepoint_onedrive.http import (
    GRAPH_BASE,
    GraphNotFoundError,
)
from app.domains.connectors.providers.microsoft_sharepoint_onedrive.normalizer import (
    normalize_discovered_site,
)
from app.domains.connectors.sdk.models import ExternalSource
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorPermissionError,
    SourcePage,
)

# One call per site for its libraries; keeps a page of the list fast.
_SITES_PER_PAGE = 10
# What the address of the list takes.
_MAX_CURSOR_LENGTH = 4096
_REFUSED = (ConnectorPermissionError, GraphNotFoundError)


def _source(found: dict[str, Any], *, name: str) -> ExternalSource:
    return ExternalSource(
        provider_source_id=found["provider_source_id"],
        name=name,
        source_type=found["source_type"],
        url=found["source_url"],
        parent_provider_source_id=found["parent_provider_source_id"],
        metadata={"selectable": True},
    )


def _position(cursor: str | None) -> tuple[str, int]:
    """The page of the site search, and how many of its sites were shown already."""
    if not cursor:
        return "", 0
    try:
        url, shown = json.loads(cursor)
        shown = int(shown)
    except (TypeError, ValueError) as exc:
        raise ConnectorContentError("not a position of this list") from exc
    if url and not str(url).startswith(f"{GRAPH_BASE}/sites?"):
        raise ConnectorContentError("not a position of this list")
    return str(url), max(0, shown)


class GraphPicker(GraphDiscovery):
    async def _pick_sources(
        self, *, access_token: str, query: str | None, cursor: str | None, page_size: int
    ) -> SourcePage:
        wanted = (query or "").strip()
        url, shown = _position(cursor)
        sources = [] if cursor else await self._one_drives(access_token, wanted)
        data = await self._request_json(
            access_token=access_token,
            url=url or f"{GRAPH_BASE}/sites",
            params=None if url else {"search": wanted or "*"},
        )
        sites = [
            normalize_discovered_site(site)
            for site in data.get("value") or []
            if isinstance(site, dict) and str(site.get("id") or "").strip()
        ]
        batch = sites[shown : shown + max(1, min(page_size, _SITES_PER_PAGE))]
        for site in batch:
            sources += await self._with_libraries(access_token, site)
        shown += len(batch)
        following: list[Any] | None = None
        if shown < len(sites):
            following = [url, shown]
        elif data.get("@odata.nextLink"):
            following = [str(data["@odata.nextLink"]), 0]
        next_cursor = json.dumps(following, separators=(",", ":")) if following else None
        if next_cursor and len(next_cursor) > _MAX_CURSOR_LENGTH:
            next_cursor = None  # A search by name still finds the sites after this one.
        return SourcePage(sources=sources, next_cursor=next_cursor)

    async def _one_drives(self, access_token: str, wanted: str) -> list[ExternalSource]:
        try:
            drives = await self.discover_my_drives(access_token=access_token)
        except _REFUSED:
            return []  # This account has no OneDrive.
        return [
            _source(drive, name=drive["name"])
            for drive in drives
            if drive["metadata"]["drive_id"] and wanted.casefold() in drive["name"].casefold()
        ]

    async def _with_libraries(
        self, access_token: str, site: dict[str, Any]
    ) -> list[ExternalSource]:
        site_id = site["metadata"]["site_id"]
        try:
            drives = await self.discover_site_drives(access_token=access_token, site_id=site_id)
        except _REFUSED:
            return []  # Found by the search, but closed to this account.
        return [
            _source(site, name=site["name"]),
            *(
                _source(drive, name=f"{site['name']} / {drive['name']}")
                for drive in drives
                if drive["metadata"]["drive_id"]
            ),
        ]
