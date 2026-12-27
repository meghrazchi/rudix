"""Microsoft SharePoint / OneDrive connector adapter."""

from __future__ import annotations

from typing import Any
from uuid import UUID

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
from app.domains.connectors.providers.microsoft_sharepoint_onedrive.http import (
    GRAPH_BASE,
    MAX_PAGE_SIZE,
)
from app.domains.connectors.providers.microsoft_sharepoint_onedrive.scope import (
    Scope,
    parse_scope,
    split_composite_id,
)
from app.domains.connectors.providers.microsoft_sharepoint_onedrive.walk import GraphWalk
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorProviderAdapter,
    DeltaPage,
    ItemPage,
)


class MicrosoftSharePointOneDriveConnectorAdapter(GraphWalk, ConnectorProviderAdapter):
    """Microsoft Graph adapter that supports SharePoint sites and OneDrive drives."""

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
        access_token = str(decrypted_credential.get("access_token") or "").strip()
        if not access_token:
            raise ConnectorAuthError("Microsoft credential is missing an access token")

        scope = parse_scope(provider_source_id, decrypted_credential)
        if scope is None:
            return ItemPage(items=[], next_cursor=None, has_more=False)

        org_uuid = UUID(organization_id)
        conn_uuid = UUID(connection_id)
        ext_src_uuid = UUID(external_source_id) if external_source_id else None
        page = await self._page_for_scope(
            scope,
            access_token=access_token,
            cursor=cursor,
            page_size=max(1, min(page_size, MAX_PAGE_SIZE)),
            organization_id=org_uuid,
            connection_id=conn_uuid,
            external_source_id=ext_src_uuid,
            decrypted_credential=decrypted_credential,
            include_deletions=False,
        )
        return page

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
        access_token = str(decrypted_credential.get("access_token") or "").strip()
        if not access_token:
            raise ConnectorAuthError("Microsoft credential is missing an access token")

        scope = parse_scope(provider_source_id, decrypted_credential)
        if scope is None:
            return DeltaPage(items=[], next_cursor=None, has_more=False)

        org_uuid = UUID(organization_id)
        conn_uuid = UUID(connection_id)
        ext_src_uuid = UUID(external_source_id) if external_source_id else None
        page = await self._delta_page_for_scope(
            scope,
            access_token=access_token,
            cursor=cursor,
            page_size=max(1, min(page_size, MAX_PAGE_SIZE)),
            organization_id=org_uuid,
            connection_id=conn_uuid,
            external_source_id=ext_src_uuid,
            decrypted_credential=decrypted_credential,
        )
        return page

    async def download_file_content(
        self,
        *,
        provider_item_id: str,
        mime_type: str | None,
        decrypted_credential: dict,
    ) -> tuple[bytes, str, str] | None:
        access_token = str(decrypted_credential.get("access_token") or "").strip()
        if not access_token:
            raise ConnectorAuthError("Microsoft credential is missing an access token")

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
        return content, filename, export_mime

    async def _page_for_scope(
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
        if scope.kind in ("site", "many"):
            return await self._page_for_site(
                scope,
                access_token=access_token,
                cursor=cursor,
                page_size=page_size,
                organization_id=organization_id,
                connection_id=connection_id,
                external_source_id=external_source_id,
                decrypted_credential=decrypted_credential,
                include_deletions=include_deletions,
            )
        if scope.kind == "drive":
            return await self._page_for_drive(
                drive_id=scope.drive_id or "",
                access_token=access_token,
                cursor=cursor,
                page_size=page_size,
                organization_id=organization_id,
                connection_id=connection_id,
                external_source_id=external_source_id,
                decrypted_credential=decrypted_credential,
                include_deletions=include_deletions,
            )
        if scope.kind == "folder":
            return await self._page_for_folder(
                drive_id=scope.drive_id or "",
                folder_id=scope.folder_id or "",
                access_token=access_token,
                cursor=cursor,
                page_size=page_size,
                organization_id=organization_id,
                connection_id=connection_id,
                external_source_id=external_source_id,
                decrypted_credential=decrypted_credential,
                include_deletions=include_deletions,
            )
        raise ValueError(f"unsupported scope kind: {scope.kind}")

    async def _delta_page_for_scope(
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
        if scope.kind in ("site", "many"):
            return await self._delta_page_for_site(
                scope,
                access_token=access_token,
                cursor=cursor,
                page_size=page_size,
                organization_id=organization_id,
                connection_id=connection_id,
                external_source_id=external_source_id,
                decrypted_credential=decrypted_credential,
            )
        if scope.kind == "drive":
            return await self._delta_page_for_drive(
                drive_id=scope.drive_id or "",
                access_token=access_token,
                cursor=cursor,
                page_size=page_size,
                organization_id=organization_id,
                connection_id=connection_id,
                external_source_id=external_source_id,
                decrypted_credential=decrypted_credential,
            )
        if scope.kind == "folder":
            return await self._delta_page_for_folder(
                drive_id=scope.drive_id or "",
                folder_id=scope.folder_id or "",
                access_token=access_token,
                cursor=cursor,
                page_size=page_size,
                organization_id=organization_id,
                connection_id=connection_id,
                external_source_id=external_source_id,
                decrypted_credential=decrypted_credential,
            )
        raise ValueError(f"unsupported scope kind: {scope.kind}")


__all__ = ["MicrosoftSharePointOneDriveConnectorAdapter"]
