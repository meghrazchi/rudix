"""Microsoft SharePoint / OneDrive connector adapter."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any
from uuid import UUID

from app.domains.connectors.providers.microsoft_sharepoint_onedrive.drives import Reading
from app.domains.connectors.providers.microsoft_sharepoint_onedrive.files import (
    DOCX,
    MAX_CONVERSION_BYTES,
    MIME_TO_EXTENSION,
    PDF_EXPORT_FORMATS,
    allowed_file_types,
    file_mime_type,
    is_deleted,
    is_folder,
    max_file_size_bytes,
    type_allowed,
)
from app.domains.connectors.providers.microsoft_sharepoint_onedrive.gone import GraphGone
from app.domains.connectors.providers.microsoft_sharepoint_onedrive.http import (
    GRAPH_BASE,
    MAX_PAGE_SIZE,
)
from app.domains.connectors.providers.microsoft_sharepoint_onedrive.picker import GraphPicker
from app.domains.connectors.providers.microsoft_sharepoint_onedrive.recheck import GraphRecheck
from app.domains.connectors.providers.microsoft_sharepoint_onedrive.scope import (
    parse_scope,
    split_composite_id,
)
from app.domains.connectors.providers.microsoft_sharepoint_onedrive.site_groups import (
    GraphSiteGroups,
)
from app.domains.connectors.schemas.access import GroupMembers, ItemAccess
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorProviderAdapter,
    ConnectorProviderUnavailableError,
    DeltaPage,
    Download,
    ItemPage,
    MissingItem,
    SourcePage,
)
from app.domains.connectors.services.sync.errors import SyncStoppedError


def _token(credential: dict[str, Any]) -> str:
    token = str(credential.get("access_token") or "").strip()
    if not token:
        raise ConnectorAuthError("Microsoft credential is missing an access token")
    return token


class MicrosoftSharePointOneDriveConnectorAdapter(
    GraphGone, GraphPicker, GraphRecheck, GraphSiteGroups, ConnectorProviderAdapter
):
    """Files of chosen SharePoint sites, libraries, and OneDrive, with who can open them."""

    # Graph reports a changed permission of a file only to apps with full control of all sites.
    rechecks_access = True
    # A library that is closed to this account for a moment is left out of the listing.
    listing_may_omit = True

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
            organization_id=organization_id,
            connection_id=connection_id,
            external_source_id=external_source_id,
            provider_source_id=provider_source_id,
            decrypted_credential=decrypted_credential,
            cursor=cursor,
            page_size=page_size,
            delta=False,
        )
        items = [change.item for change in page.items if change.item is not None]
        return ItemPage(items=items, next_cursor=page.next_cursor, has_more=page.has_more)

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
        return await self._page(
            organization_id=organization_id,
            connection_id=connection_id,
            external_source_id=external_source_id,
            provider_source_id=provider_source_id,
            decrypted_credential=decrypted_credential,
            cursor=cursor,
            page_size=page_size,
            delta=True,
        )

    async def _page(
        self,
        *,
        organization_id: str,
        connection_id: str,
        external_source_id: str | None,
        provider_source_id: str | None,
        decrypted_credential: dict,
        cursor: dict,
        page_size: int,
        delta: bool,
    ) -> DeltaPage:
        access_token = _token(decrypted_credential)
        scope = parse_scope(provider_source_id, decrypted_credential)
        if scope is None:
            raise SyncStoppedError("setup_incomplete", "Choose what to sync first.")
        reading = Reading(
            access_token=access_token,
            organization_id=UUID(organization_id),
            connection_id=UUID(connection_id),
            external_source_id=UUID(external_source_id) if external_source_id else None,
            credential=decrypted_credential,
        )
        size = max(1, min(page_size, MAX_PAGE_SIZE))
        return await self._walk(scope, reading, cursor=cursor or {}, page_size=size, delta=delta)

    async def find_gone(
        self,
        *,
        items: Sequence[MissingItem],
        provider_source_id: str | None,
        decrypted_credential: dict,
    ) -> set[str]:
        scope = parse_scope(provider_source_id, decrypted_credential)
        if scope is None:
            return set()
        return await self._find_gone(items, scope, _token(decrypted_credential))

    async def fetch_group_members(
        self, *, group_ids: Sequence[str], decrypted_credential: dict
    ) -> list[GroupMembers]:
        token = _token(decrypted_credential)
        return await self._members_of(
            group_ids, access_token=token, credential=decrypted_credential
        )

    async def fetch_item_access(
        self, *, provider_item_ids: Sequence[str], decrypted_credential: dict
    ) -> dict[str, ItemAccess]:
        return await self._access_of(
            provider_item_ids,
            access_token=_token(decrypted_credential),
            credential=decrypted_credential,
        )

    async def account_link_values(self, *, decrypted_credential: dict) -> dict[str, str]:
        """The tenant: only there does a guest have the id that the files list."""
        tenant = str((await self._organization(_token(decrypted_credential))).get("id") or "")
        if not tenant:
            raise ConnectorProviderUnavailableError("Microsoft Graph did not name the tenant")
        return {"tenant": tenant}

    async def read_own_account(self, *, decrypted_credential: dict, sign_in: dict) -> str | None:
        user = await self._request_json(
            access_token=_token(decrypted_credential),
            url=f"{GRAPH_BASE}/me",
            params={"$select": "id"},
        )
        return str(user.get("id") or "") or None

    async def discover_sources(
        self,
        *,
        decrypted_credential: dict,
        query: str | None = None,
        cursor: str | None = None,
        page_size: int = 50,
    ) -> SourcePage:
        return await self._pick_sources(
            access_token=_token(decrypted_credential),
            query=query,
            cursor=cursor,
            page_size=page_size,
        )

    async def download_file_content(
        self,
        *,
        provider_item_id: str,
        mime_type: str | None,
        decrypted_credential: dict,
    ) -> tuple[bytes, str, str] | None:
        access_token = _token(decrypted_credential)
        allowed_types = allowed_file_types(decrypted_credential)
        kind, parts = split_composite_id(provider_item_id)
        if kind != "item" or len(parts) < 2:
            return None

        drive_id, item_id = parts[0], parts[1]
        item = await self._get_item(
            access_token=access_token,
            drive_id=drive_id,
            item_id=item_id,
        )
        if is_folder(item) or is_deleted(item):
            return None

        resolved_mime = (
            file_mime_type(item) or (mime_type or "").strip().lower() or "application/octet-stream"
        )

        max_size = max_file_size_bytes(decrypted_credential)
        size = int(item.get("size") or 0)
        if size and size > max_size:
            return None

        # Everything is ingested as PDF: PDFs are fetched as-is, the other supported formats
        # are converted by Graph (``?format=pdf``); formats Graph cannot convert are skipped
        # rather than returned unconverted under a PDF label. Graph has no conversion for plain
        # text, which is taken as it is.
        if resolved_mime not in PDF_EXPORT_FORMATS:
            return None
        as_it_is = resolved_mime in ("application/pdf", "text/plain")
        if not as_it_is and size > MAX_CONVERSION_BYTES:
            if resolved_mime != DOCX:
                return None
            as_it_is = True
        export_mime = resolved_mime if as_it_is else "application/pdf"
        if not type_allowed(
            allowed_types=allowed_types,
            original_mime=resolved_mime,
            export_mime=export_mime,
            filename=str(item.get("name") or "").strip() or None,
        ):
            return None
        endpoint = f"{GRAPH_BASE}/drives/{drive_id}/items/{item_id}/content"
        params: dict[str, Any] = {}
        if not as_it_is:
            params["format"] = "pdf"

        content = await self._download_bytes(
            access_token=access_token,
            url=endpoint,
            params=params or None,
        )
        if not content:
            return None

        name = str(item.get("name") or item_id).strip()
        extension = MIME_TO_EXTENSION[export_mime]
        if as_it_is and export_mime != "application/pdf" and name.lower().endswith(extension):
            extension = ""
        filename = f"{name}{extension}"
        # Read after the text: a file that was closed in between keeps its new text closed.
        _, access = await self._read_permissions(
            access_token, decrypted_credential, drive_id, item_id
        )
        return Download(content, filename, export_mime, access)


__all__ = ["MicrosoftSharePointOneDriveConnectorAdapter"]
