"""Microsoft SharePoint / OneDrive connector adapter."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, NamedTuple
from uuid import UUID

import httpx

from app.domains.connectors.providers.microsoft_sharepoint_onedrive.normalizer import (
    normalize_discovered_drive,
    normalize_discovered_folder,
    normalize_discovered_site,
    normalize_drive_item,
)
from app.domains.connectors.schemas.connectors import NormalizedExternalItem
from app.domains.connectors.sdk.rate_limits import raise_for_rate_limit
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderAdapter,
    ConnectorProviderUnavailableError,
    ConnectorRateLimitError,
    DeltaItem,
    DeltaPage,
    ItemPage,
)

_GRAPH_BASE = "https://graph.microsoft.com/v1.0"
_DEFAULT_TIMEOUT = 30.0
_MAX_PAGE_SIZE = 200
_DEFAULT_MAX_FILE_SIZE_MB = 250
_DEFAULT_DOWNLOAD_RETRIES = 2
# Graph converts files up to this size only.
_MAX_CONVERSION_BYTES = 2 * 1024 * 1024
_DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"

_PDF_EXPORT_FORMATS = {
    "application/pdf",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "text/plain",
    "text/markdown",
    "text/x-markdown",
}

_MIME_TO_EXTENSION = {
    "application/pdf": ".pdf",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": ".docx",
    "application/vnd.openxmlformats-officedocument.presentationml.presentation": ".pptx",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": ".xlsx",
    "text/plain": ".txt",
    "text/markdown": ".md",
    "text/x-markdown": ".md",
}


@dataclass(frozen=True)
class _Scope:
    kind: str
    site_id: str | None = None
    drive_id: str | None = None
    folder_id: str | None = None
    # Several chosen sources, read one after the other.
    targets: tuple[_Scope, ...] = ()

    @property
    def source_id(self) -> str:
        parts = (self.kind, self.site_id, self.drive_id, self.folder_id)
        return ":".join(part for part in parts if part)


class _ResyncRequiredError(ConnectorContentError):
    """Graph no longer knows the change position (410)."""


class _Walk(NamedTuple):
    items: list[Any]
    next_cursor: dict[str, Any] | None = None
    has_more: bool = False
    full_pass_needed: bool = False


def _bearer_headers(access_token: str) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {access_token}",
        "Accept": "application/json",
    }


def _raise_for_status(response: httpx.Response) -> None:
    raise_for_rate_limit(response.status_code, dict(response.headers))
    if response.status_code == 401:
        raise ConnectorAuthError("Microsoft Graph returned 401: the sign-in is no longer valid")
    if response.status_code == 403:
        # One closed site or file; the sign-in itself still works.
        raise ConnectorPermissionError("Microsoft Graph returned 403: no access to this source")
    if response.status_code == 410:
        raise _ResyncRequiredError("Microsoft Graph no longer knows the change position")
    if response.status_code == 404:
        raise ConnectorContentError("Microsoft Graph could not find the requested item")
    if response.status_code >= 500:
        raise ConnectorProviderUnavailableError(
            f"Microsoft Graph returned {response.status_code}: provider unavailable."
        )
    response.raise_for_status()


def _normalize_string_list(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    result: list[str] = []
    for raw in value:
        item = str(raw).strip()
        if item and item not in result:
            result.append(item)
    return result


def _split_composite_id(value: str) -> tuple[str, list[str]]:
    parts = [part.strip() for part in value.split(":") if part.strip()]
    if not parts:
        raise ValueError("provider identifier must not be blank")
    return parts[0], parts[1:]


def _parse_scope(provider_source_id: str | None, credential: dict[str, Any]) -> _Scope | None:
    if provider_source_id:
        kind, parts = _split_composite_id(provider_source_id)
        if kind == "site" and parts:
            return _Scope(kind="site", site_id=parts[0])
        if kind == "drive" and parts:
            return _Scope(kind="drive", drive_id=parts[0])
        if kind == "folder" and len(parts) >= 2:
            return _Scope(kind="folder", drive_id=parts[0], folder_id=parts[1])
        raise ValueError(f"unsupported provider_source_id: {provider_source_id}")

    site_ids = _normalize_string_list(credential.get("site_ids"))
    drive_ids = _normalize_string_list(credential.get("drive_ids"))
    folder_ids = _normalize_string_list(credential.get("folder_ids"))

    # The narrowest kind of choice counts: folders, else drives, else sites.
    scopes: tuple[_Scope, ...] = ()
    if folder_ids:
        # Folder IDs in config are expected to be Graph composite ids.
        scopes = tuple(_folder_scope(value) for value in folder_ids)
    elif drive_ids:
        scopes = tuple(_single_scope(value, "drive") for value in drive_ids)
    elif site_ids:
        scopes = tuple(_single_scope(value, "site") for value in site_ids)
    if len(scopes) > 1:
        return _Scope(kind="many", targets=scopes)
    return scopes[0] if scopes else None


def _folder_scope(value: str) -> _Scope:
    kind, parts = _split_composite_id(value)
    if kind != "folder" or len(parts) < 2:
        raise ValueError("folder_ids must use the folder:<drive_id>:<folder_id> format")
    return _Scope(kind="folder", drive_id=parts[0], folder_id=parts[1])


def _single_scope(value: str, wanted: str) -> _Scope:
    kind, parts = _split_composite_id(value)
    if kind != wanted or not parts:
        raise ValueError(f"{wanted}_ids must use the {wanted}:<{wanted}_id> format")
    if wanted == "site":
        return _Scope(kind="site", site_id=parts[0])
    return _Scope(kind="drive", drive_id=parts[0])


def _allowed_file_types(credential: dict[str, Any]) -> set[str]:
    raw = credential.get("allowed_file_types") or credential.get("allowed_mime_types") or []
    if isinstance(raw, str):
        raw_values = [part.strip() for part in raw.split(",")]
    elif isinstance(raw, list):
        raw_values = [str(part).strip() for part in raw]
    else:
        raw_values = []
    return {value.lower() for value in raw_values if value}


def _mime_candidates(mime_type: str | None) -> set[str]:
    if not mime_type:
        return set()
    normalized = mime_type.lower().strip()
    candidates = {normalized}
    extension = _MIME_TO_EXTENSION.get(normalized)
    if extension:
        candidates.add(extension)
        candidates.add(extension.lstrip("."))
    return candidates


def _type_allowed(
    *,
    allowed_types: set[str],
    original_mime: str | None,
    export_mime: str,
    filename: str | None = None,
) -> bool:
    if not allowed_types:
        return True

    candidates = set(_mime_candidates(original_mime))
    candidates.update(_mime_candidates(export_mime))
    if filename:
        suffix = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
        if suffix:
            candidates.add(suffix)
            candidates.add(f".{suffix}")
    return any(candidate in allowed_types for candidate in candidates)


def _max_file_size_bytes(credential: dict[str, Any]) -> int:
    raw_mb = credential.get("max_file_size_mb")
    try:
        if raw_mb is None:
            return _DEFAULT_MAX_FILE_SIZE_MB * 1024 * 1024
        size_mb = int(raw_mb)
    except (TypeError, ValueError):
        return _DEFAULT_MAX_FILE_SIZE_MB * 1024 * 1024
    return max(1, size_mb) * 1024 * 1024


def _permission_import_behavior(credential: dict[str, Any]) -> str:
    behavior = str(credential.get("permission_import_behavior") or "direct").strip().lower()
    return behavior if behavior in {"none", "direct"} else "direct"


def _file_mime_type(item: dict[str, Any]) -> str | None:
    file_facet = item.get("file") or {}
    mime_type = file_facet.get("mimeType") or item.get("mimeType")
    if mime_type:
        return str(mime_type).strip().lower()
    return None


def _is_folder(item: dict[str, Any]) -> bool:
    return bool(item.get("folder"))


def _is_deleted(item: dict[str, Any]) -> bool:
    return "deleted" in item


def _source_id(drive_id: str, folder_id: str | None) -> str:
    return f"folder:{drive_id}:{folder_id}" if folder_id else f"drive:{drive_id}"


def _next_position(
    data: dict[str, Any], drive_id: str, folder_id: str | None
) -> dict[str, Any] | None:
    """The next page, or at the end the position the next delta starts from (``done``)."""
    if data.get("@odata.nextLink"):
        return {"next_url": data["@odata.nextLink"]}
    if data.get("@odata.deltaLink"):
        source = _source_id(drive_id, folder_id)
        return {"next_url": data["@odata.deltaLink"], "done": True, "source": source}
    return None


class MicrosoftSharePointOneDriveConnectorAdapter(ConnectorProviderAdapter):
    """Microsoft Graph adapter that supports SharePoint sites and OneDrive drives."""

    def __init__(
        self,
        *,
        timeout: float = _DEFAULT_TIMEOUT,
        max_retries: int = _DEFAULT_DOWNLOAD_RETRIES,
    ) -> None:
        self._timeout = timeout
        self._max_retries = max(0, max_retries)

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

        scope = _parse_scope(provider_source_id, decrypted_credential)
        if scope is None:
            return ItemPage(items=[], next_cursor=None, has_more=False)

        org_uuid = UUID(organization_id)
        conn_uuid = UUID(connection_id)
        ext_src_uuid = UUID(external_source_id) if external_source_id else None
        page = await self._page_for_scope(
            scope,
            access_token=access_token,
            cursor=cursor,
            page_size=max(1, min(page_size, _MAX_PAGE_SIZE)),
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

        scope = _parse_scope(provider_source_id, decrypted_credential)
        if scope is None:
            return DeltaPage(items=[], next_cursor=None, has_more=False)

        org_uuid = UUID(organization_id)
        conn_uuid = UUID(connection_id)
        ext_src_uuid = UUID(external_source_id) if external_source_id else None
        page = await self._delta_page_for_scope(
            scope,
            access_token=access_token,
            cursor=cursor,
            page_size=max(1, min(page_size, _MAX_PAGE_SIZE)),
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

        allowed_types = _allowed_file_types(decrypted_credential)
        kind, parts = _split_composite_id(provider_item_id)
        if kind != "item" or len(parts) < 2:
            return None

        drive_id, item_id = parts[0], parts[1]
        item = await self._get_item(
            access_token=access_token,
            drive_id=drive_id,
            item_id=item_id,
        )
        if _is_folder(item) or _is_deleted(item):
            return None

        resolved_mime = (
            _file_mime_type(item) or (mime_type or "").strip().lower() or "application/octet-stream"
        )

        max_size = _max_file_size_bytes(decrypted_credential)
        size = int(item.get("size") or 0)
        if size and size > max_size:
            return None

        # Everything is ingested as PDF: PDFs are fetched as-is, the other supported formats
        # are converted by Graph (``?format=pdf``); formats Graph cannot convert are skipped
        # rather than returned unconverted under a PDF label. Graph has no conversion for plain
        # text, which is taken as it is.
        if resolved_mime not in _PDF_EXPORT_FORMATS:
            return None
        as_it_is = resolved_mime in ("application/pdf", "text/plain")
        if not as_it_is and size > _MAX_CONVERSION_BYTES:
            if resolved_mime != _DOCX:
                return None
            as_it_is = True
        export_mime = resolved_mime if as_it_is else "application/pdf"
        if not _type_allowed(
            allowed_types=allowed_types,
            original_mime=resolved_mime,
            export_mime=export_mime,
            filename=str(item.get("name") or "").strip() or None,
        ):
            return None
        endpoint = f"{_GRAPH_BASE}/drives/{drive_id}/items/{item_id}/content"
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
        extension = _MIME_TO_EXTENSION[export_mime]
        if as_it_is and export_mime != "application/pdf" and name.lower().endswith(extension):
            extension = ""
        filename = f"{name}{extension}"
        return content, filename, export_mime

    async def discover_sites(
        self,
        *,
        access_token: str,
        page_size: int = 50,
        cursor: dict | None = None,
    ) -> tuple[list[dict[str, Any]], dict | None, bool]:
        params: dict[str, Any] = {
            "search": "*",
            "$top": max(1, min(page_size, _MAX_PAGE_SIZE)),
        }
        if cursor and cursor.get("next_url"):
            data = await self._request_json(
                access_token=access_token,
                url=str(cursor["next_url"]),
            )
        else:
            data = await self._request_json(
                access_token=access_token,
                url=f"{_GRAPH_BASE}/sites",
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
            url=f"{_GRAPH_BASE}/sites/{site_id}/drives",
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
            url=f"{_GRAPH_BASE}/me/drives",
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
            f"{_GRAPH_BASE}/drives/{drive_id}/items/{folder_id}/children"
            if folder_id
            else f"{_GRAPH_BASE}/drives/{drive_id}/root/children"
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
            if isinstance(item, dict) and _is_folder(item)
        ]

    async def _page_for_scope(
        self,
        scope: _Scope,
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
        scope: _Scope,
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

    async def _page_for_site(
        self,
        scope: _Scope,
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
        scope: _Scope,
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

    async def _sources_of(self, scope: _Scope, access_token: str) -> dict[str, str | None]:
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
        scope: _Scope,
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
            kind, parts = _split_composite_id(source)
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
                url = f"{_GRAPH_BASE}/drives/{drive_id}/items/{folder_id}/delta"
            else:
                url = f"{_GRAPH_BASE}/drives/{drive_id}/root/delta"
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
            if _is_deleted(raw_item):
                if include_deletions:
                    # Deletions are surfaced by delta_sync only.  Full sync ignores them.
                    continue
                continue
            permissions = []
            if _permission_import_behavior(decrypted_credential) != "none":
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
        source = _source_id(drive_id, folder_id)
        if "links" in cursor or cursor.get("source", source) != source:
            return DeltaPage(full_pass_needed=True)  # Another choice than in the last sync.
        url = str(cursor.get("next_url") or "").strip()
        if not url:
            if folder_id:
                url = f"{_GRAPH_BASE}/drives/{drive_id}/items/{folder_id}/delta"
            else:
                url = f"{_GRAPH_BASE}/drives/{drive_id}/root/delta"
        try:
            data = await self._request_json(
                access_token=access_token,
                url=url,
                params={"$top": page_size} if "delta" in url and "?" not in url else None,
            )
        except _ResyncRequiredError:
            return DeltaPage(full_pass_needed=True)

        delta_items: list[DeltaItem] = []
        for raw_item in data.get("value") or []:
            if not isinstance(raw_item, dict):
                continue
            item_id = str(raw_item.get("id") or "").strip()
            if not item_id:
                continue
            provider_item_id = f"item:{drive_id}:{item_id}"
            if _is_deleted(raw_item):
                delta_items.append(DeltaItem(provider_item_id=provider_item_id, is_deleted=True))
                continue
            permissions = []
            if _permission_import_behavior(decrypted_credential) != "none":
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
            url=f"{_GRAPH_BASE}/drives/{drive_id}/items/{item_id}",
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
                url=f"{_GRAPH_BASE}/drives/{drive_id}/items/{item_id}/permissions",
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

    async def _download_bytes(
        self,
        *,
        access_token: str,
        url: str,
        params: dict[str, Any] | None = None,
    ) -> bytes:
        response = await self._request_response(
            access_token=access_token,
            url=url,
            params=params,
            follow_redirects=True,
        )
        return response.content

    async def _request_json(
        self,
        *,
        access_token: str,
        url: str,
        params: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        response = await self._request_response(
            access_token=access_token,
            url=url,
            params=params,
        )
        try:
            data = response.json()
        except ValueError:
            data = None
        if not isinstance(data, dict):
            raise ConnectorProviderUnavailableError("Microsoft Graph returned an invalid payload")
        return data

    async def _request_response(
        self,
        *,
        access_token: str,
        url: str,
        params: dict[str, Any] | None = None,
        follow_redirects: bool = False,
    ) -> httpx.Response:
        if not url.startswith(f"{_GRAPH_BASE}/"):
            raise ConnectorContentError("Microsoft Graph returned a link to another host")
        last_error: Exception | None = None
        for attempt in range(self._max_retries + 1):
            try:
                async with httpx.AsyncClient(timeout=self._timeout) as client:
                    response = await client.get(
                        url,
                        params=params,
                        headers=_bearer_headers(access_token),
                        follow_redirects=follow_redirects,
                    )
                _raise_for_status(response)
                return response
            except ConnectorRateLimitError:
                raise
            except ConnectorAuthError:
                raise
            except (ConnectorContentError, ConnectorPermissionError):
                raise
            except (httpx.TransportError, ConnectorProviderUnavailableError) as exc:
                last_error = exc
                if attempt >= self._max_retries:
                    break
                await asyncio.sleep(min(2**attempt, 4))
            except httpx.HTTPStatusError as exc:
                last_error = exc
                if attempt >= self._max_retries:
                    break
                await asyncio.sleep(min(2**attempt, 4))
        if isinstance(last_error, ConnectorProviderUnavailableError):
            raise last_error
        raise ConnectorProviderUnavailableError("Microsoft Graph request failed")


__all__ = ["MicrosoftSharePointOneDriveConnectorAdapter"]
