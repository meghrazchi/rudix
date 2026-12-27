"""Lists the sites, libraries, and folders a person can choose from."""

from __future__ import annotations

from typing import Any

from app.domains.connectors.providers.microsoft_sharepoint_onedrive.files import (
    is_folder,
)
from app.domains.connectors.providers.microsoft_sharepoint_onedrive.http import (
    GRAPH_BASE,
    MAX_PAGE_SIZE,
    GraphHttp,
)
from app.domains.connectors.providers.microsoft_sharepoint_onedrive.normalizer import (
    normalize_discovered_drive,
    normalize_discovered_folder,
    normalize_discovered_site,
)


class GraphDiscovery(GraphHttp):
    async def discover_sites(
        self,
        *,
        access_token: str,
        page_size: int = 50,
        cursor: dict | None = None,
    ) -> tuple[list[dict[str, Any]], dict | None, bool]:
        params: dict[str, Any] = {
            "search": "*",
            "$top": max(1, min(page_size, MAX_PAGE_SIZE)),
        }
        if cursor and cursor.get("next_url"):
            data = await self._request_json(
                access_token=access_token,
                url=str(cursor["next_url"]),
            )
        else:
            data = await self._request_json(
                access_token=access_token,
                url=f"{GRAPH_BASE}/sites",
                params=params,
            )
        values = data.get("value") or []
        sites = [normalize_discovered_site(site) for site in values if isinstance(site, dict)]
        next_url = data.get("@odata.nextLink")
        return sites, ({"next_url": next_url} if next_url else None), bool(next_url)

    async def discover_site_drives(
        self,
        *,
        access_token: str,
        site_id: str,
    ) -> list[dict[str, Any]]:
        data = await self._request_json(
            access_token=access_token,
            url=f"{GRAPH_BASE}/sites/{site_id}/drives",
        )
        values = data.get("value") or []
        return [
            normalize_discovered_drive(drive, site_id=site_id)
            for drive in values
            if isinstance(drive, dict)
        ]

    async def discover_my_drives(self, *, access_token: str) -> list[dict[str, Any]]:
        data = await self._request_json(
            access_token=access_token,
            url=f"{GRAPH_BASE}/me/drives",
        )
        values = data.get("value") or []
        return [
            normalize_discovered_drive(drive, site_id=None)
            for drive in values
            if isinstance(drive, dict)
        ]

    async def discover_drive_children(
        self,
        *,
        access_token: str,
        drive_id: str,
        folder_id: str | None = None,
    ) -> list[dict[str, Any]]:
        url = (
            f"{GRAPH_BASE}/drives/{drive_id}/items/{folder_id}/children"
            if folder_id
            else f"{GRAPH_BASE}/drives/{drive_id}/root/children"
        )
        data = await self._request_json(access_token=access_token, url=url)
        values = data.get("value") or []
        parent_source_id = f"folder:{drive_id}:{folder_id}" if folder_id else f"drive:{drive_id}"
        return [
            normalize_discovered_folder(
                item,
                drive_id=drive_id,
                parent_provider_source_id=parent_source_id,
            )
            for item in values
            if isinstance(item, dict) and is_folder(item)
        ]
