"""One page of a library or folder, for a full pass or a delta."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from app.domains.connectors.providers.microsoft_sharepoint_onedrive.files import (
    is_deleted,
    permission_import_behavior,
)
from app.domains.connectors.providers.microsoft_sharepoint_onedrive.http import (
    GRAPH_BASE,
    GraphHttp,
    ResyncRequiredError,
)
from app.domains.connectors.providers.microsoft_sharepoint_onedrive.normalizer import (
    normalize_drive_item,
)
from app.domains.connectors.providers.microsoft_sharepoint_onedrive.scope import (
    source_id,
)
from app.domains.connectors.schemas.connectors import NormalizedExternalItem
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorPermissionError,
    DeltaItem,
    DeltaPage,
    ItemPage,
)


def _next_position(
    data: dict[str, Any], drive_id: str, folder_id: str | None
) -> dict[str, Any] | None:
    """The next page, or at the end the position the next delta starts from (``done``)."""
    if data.get("@odata.nextLink"):
        return {"next_url": data["@odata.nextLink"]}
    if data.get("@odata.deltaLink"):
        source = source_id(drive_id, folder_id)
        return {"next_url": data["@odata.deltaLink"], "done": True, "source": source}
    return None


class GraphDrives(GraphHttp):
    async def _page_for_drive(
        self,
        *,
        drive_id: str,
        access_token: str,
        cursor: dict,
        page_size: int,
        organization_id: UUID,
        connection_id: UUID,
        external_source_id: UUID | None,
        decrypted_credential: dict,
        include_deletions: bool,
        site_id: str | None = None,
    ) -> ItemPage:
        return await self._page_for_drive_or_folder(
            access_token=access_token,
            drive_id=drive_id,
            folder_id=None,
            cursor=cursor,
            page_size=page_size,
            organization_id=organization_id,
            connection_id=connection_id,
            external_source_id=external_source_id,
            decrypted_credential=decrypted_credential,
            include_deletions=include_deletions,
            site_id=site_id,
        )

    async def _delta_page_for_drive(
        self,
        *,
        drive_id: str,
        access_token: str,
        cursor: dict,
        page_size: int,
        organization_id: UUID,
        connection_id: UUID,
        external_source_id: UUID | None,
        decrypted_credential: dict,
        site_id: str | None = None,
    ) -> DeltaPage:
        return await self._delta_page_for_drive_or_folder(
            access_token=access_token,
            drive_id=drive_id,
            folder_id=None,
            cursor=cursor,
            page_size=page_size,
            organization_id=organization_id,
            connection_id=connection_id,
            external_source_id=external_source_id,
            decrypted_credential=decrypted_credential,
            site_id=site_id,
        )

    async def _page_for_folder(
        self,
        *,
        drive_id: str,
        folder_id: str,
        access_token: str,
        cursor: dict,
        page_size: int,
        organization_id: UUID,
        connection_id: UUID,
        external_source_id: UUID | None,
        decrypted_credential: dict,
        include_deletions: bool,
        site_id: str | None = None,
    ) -> ItemPage:
        return await self._page_for_drive_or_folder(
            access_token=access_token,
            drive_id=drive_id,
            folder_id=folder_id,
            cursor=cursor,
            page_size=page_size,
            organization_id=organization_id,
            connection_id=connection_id,
            external_source_id=external_source_id,
            decrypted_credential=decrypted_credential,
            include_deletions=include_deletions,
            site_id=site_id,
        )

    async def _delta_page_for_folder(
        self,
        *,
        drive_id: str,
        folder_id: str,
        access_token: str,
        cursor: dict,
        page_size: int,
        organization_id: UUID,
        connection_id: UUID,
        external_source_id: UUID | None,
        decrypted_credential: dict,
        site_id: str | None = None,
    ) -> DeltaPage:
        return await self._delta_page_for_drive_or_folder(
            access_token=access_token,
            drive_id=drive_id,
            folder_id=folder_id,
            cursor=cursor,
            page_size=page_size,
            organization_id=organization_id,
            connection_id=connection_id,
            external_source_id=external_source_id,
            decrypted_credential=decrypted_credential,
            site_id=site_id,
        )

    async def _page_for_drive_or_folder(
        self,
        *,
        access_token: str,
        drive_id: str,
        folder_id: str | None,
        cursor: dict,
        page_size: int,
        organization_id: UUID,
        connection_id: UUID,
        external_source_id: UUID | None,
        decrypted_credential: dict,
        include_deletions: bool,
        site_id: str | None = None,
    ) -> ItemPage:
        if cursor.get("done"):
            # The empty last page: the cursor of this request is where the next delta starts.
            return ItemPage(items=[], next_cursor=None, has_more=False)
        url = str(cursor.get("next_url") or "").strip()
        if not url:
            if folder_id:
                url = f"{GRAPH_BASE}/drives/{drive_id}/items/{folder_id}/delta"
            else:
                url = f"{GRAPH_BASE}/drives/{drive_id}/root/delta"
        data = await self._request_json(
            access_token=access_token,
            url=url,
            params={"$top": page_size} if "delta" in url and "?" not in url else None,
        )
        values = data.get("value") or []
        items: list[NormalizedExternalItem] = []
        for raw_item in values:
            if not isinstance(raw_item, dict):
                continue
            if is_deleted(raw_item):
                if include_deletions:
                    # Deletions are surfaced by delta_sync only.  Full sync ignores them.
                    continue
                continue
            permissions = []
            if permission_import_behavior(decrypted_credential) != "none":
                permissions = await self._get_permissions(
                    access_token=access_token,
                    drive_id=drive_id,
                    item_id=str(raw_item.get("id") or "").strip(),
                )
            items.append(
                normalize_drive_item(
                    raw_item,
                    organization_id=organization_id,
                    connection_id=connection_id,
                    external_source_id=external_source_id,
                    sync_version=1,
                    site_id=site_id,
                    drive_id=drive_id,
                    permissions=permissions,
                )
            )

        next_cursor = _next_position(data, drive_id, folder_id)
        return ItemPage(items=items, next_cursor=next_cursor, has_more=next_cursor is not None)

    async def _delta_page_for_drive_or_folder(
        self,
        *,
        access_token: str,
        drive_id: str,
        folder_id: str | None,
        cursor: dict,
        page_size: int,
        organization_id: UUID,
        connection_id: UUID,
        external_source_id: UUID | None,
        decrypted_credential: dict,
        site_id: str | None = None,
    ) -> DeltaPage:
        source = source_id(drive_id, folder_id)
        if "links" in cursor or cursor.get("source", source) != source:
            return DeltaPage(full_pass_needed=True)  # Another choice than in the last sync.
        url = str(cursor.get("next_url") or "").strip()
        if not url:
            if folder_id:
                url = f"{GRAPH_BASE}/drives/{drive_id}/items/{folder_id}/delta"
            else:
                url = f"{GRAPH_BASE}/drives/{drive_id}/root/delta"
        try:
            data = await self._request_json(
                access_token=access_token,
                url=url,
                params={"$top": page_size} if "delta" in url and "?" not in url else None,
            )
        except ResyncRequiredError:
            return DeltaPage(full_pass_needed=True)

        delta_items: list[DeltaItem] = []
        for raw_item in data.get("value") or []:
            if not isinstance(raw_item, dict):
                continue
            item_id = str(raw_item.get("id") or "").strip()
            if not item_id:
                continue
            provider_item_id = f"item:{drive_id}:{item_id}"
            if is_deleted(raw_item):
                delta_items.append(DeltaItem(provider_item_id=provider_item_id, is_deleted=True))
                continue
            permissions = []
            if permission_import_behavior(decrypted_credential) != "none":
                permissions = await self._get_permissions(
                    access_token=access_token,
                    drive_id=drive_id,
                    item_id=item_id,
                )
            normalized = normalize_drive_item(
                raw_item,
                organization_id=organization_id,
                connection_id=connection_id,
                external_source_id=external_source_id,
                sync_version=1,
                site_id=site_id,
                drive_id=drive_id,
                permissions=permissions,
            )
            delta_items.append(
                DeltaItem(provider_item_id=provider_item_id, is_deleted=False, item=normalized)
            )

        next_cursor = _next_position(data, drive_id, folder_id)
        has_more = next_cursor is not None and not next_cursor.get("done")
        return DeltaPage(items=delta_items, next_cursor=next_cursor, has_more=has_more)

    async def _get_item(
        self,
        *,
        access_token: str,
        drive_id: str,
        item_id: str,
    ) -> dict[str, Any]:
        return await self._request_json(
            access_token=access_token,
            url=f"{GRAPH_BASE}/drives/{drive_id}/items/{item_id}",
            params={
                "$select": (
                    "id,name,size,webUrl,createdDateTime,lastModifiedDateTime,"
                    "parentReference,file,folder,deleted,eTag,cTag,createdBy,lastModifiedBy,"
                    "sharepointIds"
                )
            },
        )

    async def _get_permissions(
        self,
        *,
        access_token: str,
        drive_id: str,
        item_id: str,
    ) -> list[dict[str, Any]]:
        try:
            data = await self._request_json(
                access_token=access_token,
                url=f"{GRAPH_BASE}/drives/{drive_id}/items/{item_id}/permissions",
            )
        except (ConnectorPermissionError, ConnectorContentError):
            # Hidden, or deleted a moment ago. One such file must not stop the others, and an
            # entry keeps it from looking like a file without restrictions.
            return [{"id": None, "roles": [], "unreadable": True}]
        permissions = []
        for entry in data.get("value") or []:
            if not isinstance(entry, dict):
                continue
            permissions.append(
                {
                    "id": entry.get("id"),
                    "roles": entry.get("roles") or [],
                    "grantedToV2": entry.get("grantedToV2"),
                    "grantedToIdentitiesV2": entry.get("grantedToIdentitiesV2"),
                    "inheritedFrom": entry.get("inheritedFrom"),
                    "link": entry.get("link"),
                }
            )
        return permissions
