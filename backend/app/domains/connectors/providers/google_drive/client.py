"""HTTP calls to the Google Drive API v3 and the Directory API, and their error mapping."""

from __future__ import annotations

from typing import Any

import httpx

from app.domains.connectors.sdk.json_text import whole_characters
from app.domains.connectors.sdk.rate_limits import parse_retry_after, raise_for_rate_limit
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
    ConnectorRateLimitError,
)

_ROOT = "https://www.googleapis.com/drive/v3"
FILES_URL = f"{_ROOT}/files"
MAX_DOWNLOAD_BYTES = 100 * 1024 * 1024
_MAX_PAGE_SIZE = 1000
_PERMISSION = (
    "id,type,role,emailAddress,displayName,domain,allowFileDiscovery,view,deleted,"
    "expirationTime,inheritedPermissionsDisabled,permissionDetails"
)
# What says who may read a file. Google fills ``permissions`` outside of shared drives only.
_READERS = f"id,mimeType,parents,driveId,hasAugmentedPermissions,permissions({_PERMISSION})"
_FILE = f"{_READERS},name,modifiedTime,createdTime,webViewLink,owners,size,md5Checksum,trashed"
_DRIVE = "id,name,restrictions"
_MAX_PERMISSION_PAGES = 20
# Drive also tells of a rate limit with 403 and one of these reasons.
_LIMIT_REASONS = {"rateLimitExceeded", "userRateLimitExceeded", "dailyLimitExceeded"}
# Other reasons of a 403 are about one file, or about a scope that was not approved.
_FILE_REASONS = {
    "cannotDownloadFile",
    "exportSizeLimitExceeded",
    "fileNotDownloadable",
    "fileNotExportable",
    "insufficientFilePermissions",
}


class DriveTokenRejectedError(ConnectorContentError):
    """A page token of a file list is too old; the list has to start again."""


class DriveNotFoundError(ConnectorContentError):
    """Deleted, or hidden from the connected account: Google does not say which."""


def bearer_headers(access_token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {access_token}", "Accept": "application/json"}


def _reasons(response: httpx.Response) -> set[str]:
    try:
        errors = whole_characters(response.json())["error"]["errors"]
        return {str(entry.get("reason")) for entry in errors}
    except (ValueError, KeyError, TypeError, AttributeError):
        return set()


def raise_for_status(response: httpx.Response) -> None:
    status = response.status_code
    if status == 200:
        return
    raise_for_rate_limit(status, dict(response.headers))
    reasons = _reasons(response) if status == 403 else set()
    if status == 401 or "insufficientPermissions" in reasons:
        raise ConnectorAuthError(
            f"Google Drive returned {status}: credential is invalid or has insufficient scope."
        )
    if reasons & _LIMIT_REASONS:
        seconds = parse_retry_after(dict(response.headers))
        raise ConnectorRateLimitError(
            f"Google Drive asks to wait {seconds}s", retry_after_seconds=seconds
        )
    if reasons & _FILE_REASONS:
        raise ConnectorContentError("Google Drive does not allow this file to be read.")
    if status == 403:
        raise ConnectorPermissionError("Google Drive returned 403: no access to this file.")
    if status == 404:
        raise DriveNotFoundError("Google Drive does not have this file any more (HTTP 404).")
    if status >= 500:
        raise ConnectorProviderUnavailableError(
            f"Google Drive returned {status}: provider unavailable."
        )
    raise ConnectorContentError(f"Google Drive did not accept the request (HTTP {status}).")


class DriveClient:
    def __init__(self, access_token: str, *, timeout: float) -> None:
        self._headers = bearer_headers(access_token)
        self._timeout = timeout

    async def _get(self, url: str, params: dict[str, Any]) -> dict[str, Any]:
        try:
            async with httpx.AsyncClient(timeout=self._timeout) as client:
                response = await client.get(url, params=params, headers=self._headers)
        except httpx.TransportError as exc:
            raise _unreachable(exc) from exc
        if response.status_code == 400 and url == FILES_URL and "pageToken" in params:
            raise DriveTokenRejectedError("Google Drive no longer knows the page token.")
        raise_for_status(response)
        try:
            data = whole_characters(response.json())
        except ValueError:
            data = None
        if not isinstance(data, dict):
            raise ConnectorProviderUnavailableError("Google Drive sent an unreadable answer.")
        return data

    async def list_files(
        self, *, query: str, page_token: str | None, page_size: int, all_drives: bool, corpora: str
    ) -> tuple[list[dict[str, Any]], str | None]:
        """One page of files and the token of the next one."""
        params: dict[str, Any] = {
            "q": query,
            "fields": f"nextPageToken,incompleteSearch,files({_FILE})",
            "pageSize": min(page_size, _MAX_PAGE_SIZE),
            "orderBy": "modifiedTime",
        }
        if page_token:
            params["pageToken"] = page_token
        if all_drives:
            params["includeItemsFromAllDrives"] = "true"
            params["supportsAllDrives"] = "true"
        if corpora:
            params["corpora"] = corpora
        data = await self._get(FILES_URL, params)
        if data.get("incompleteSearch"):
            # A full pass would delete what is missing here.
            raise ConnectorProviderUnavailableError(
                "Google Drive could not search every shared drive. Choose single folders."
            )
        return _entries(data, "files", "id"), _following(data, page_token)

    async def find_folders(
        self, *, query: str, page_token: str | None, size: int
    ) -> tuple[list[dict[str, Any]], str | None]:
        """Folders to choose from; it does no harm when some are missing."""
        params: dict[str, Any] = {
            "q": query,
            "fields": "nextPageToken,files(id,name,driveId)",
            "pageSize": size,
            "orderBy": "name",
            "corpora": "allDrives",
            "includeItemsFromAllDrives": "true",
            "supportsAllDrives": "true",
        }
        if page_token:
            params["pageToken"] = page_token
        data = await self._get(FILES_URL, params)
        return _entries(data, "files", "id"), _following(data, page_token)

    async def list_drives(
        self, *, query: str = "", page_token: str | None, size: int
    ) -> tuple[list[dict[str, Any]], str | None]:
        """One page of the shared drives the account is a member of."""
        params: dict[str, Any] = {"pageSize": size, "fields": f"nextPageToken,drives({_DRIVE})"}
        if query:
            params["q"] = query
        if page_token:
            params["pageToken"] = page_token
        data = await self._get(f"{_ROOT}/drives", params)
        return _entries(data, "drives", "id"), _following(data, page_token)

    async def drive(self, drive_id: str) -> dict[str, Any] | None:
        """A shared drive, or None when the account is not a member of it."""
        drive = await self._if_shown(f"{_ROOT}/drives/{drive_id}", {"fields": _DRIVE})
        return drive if drive and drive.get("id") else None

    async def readers_of(self, file_id: str) -> dict[str, Any] | None:
        """What says who may read a file now, or None when it is hidden."""
        params = {"fields": _READERS, "supportsAllDrives": "true"}
        return await self._if_shown(f"{FILES_URL}/{file_id}", params)

    async def permissions(self, file_id: str) -> list[dict[str, Any]] | None:
        """Every permission of a file, folder, or shared drive; None when they are not shown."""
        rows: list[dict[str, Any]] = []
        token = None
        for _ in range(_MAX_PERMISSION_PAGES):
            params: dict[str, Any] = {
                "fields": f"nextPageToken,permissions({_PERMISSION})",
                "pageSize": 100,
                "supportsAllDrives": "true",
            }
            if token:
                params["pageToken"] = token
            data = await self._if_shown(f"{FILES_URL}/{file_id}/permissions", params)
            if data is None:
                return None
            rows += _entries(data, "permissions", "type")
            token = _following(data, token)
            if token is None:
                return rows
        return None

    async def own_address(self) -> object:
        """The address of the connected account."""
        data = await self._get(f"{_ROOT}/about", {"fields": "user(emailAddress)"})
        user = data.get("user")
        return user.get("emailAddress") if isinstance(user, dict) else None

    async def own_account(self) -> str:
        """The id of the connected account, or an empty text when Google does not tell it."""
        data = await self._if_shown(f"{_ROOT}/about", {"fields": "user(permissionId)"})
        user = (data or {}).get("user")
        return str(user.get("permissionId") or "") if isinstance(user, dict) else ""

    async def directory_page(
        self, url: str, name: str, params: dict[str, Any], page_token: str | None
    ) -> tuple[list[dict[str, Any]], str | None]:
        """One page of a list of the Directory API."""
        data = await self._get(url, {**params, "pageToken": page_token} if page_token else params)
        return _entries(data, name, "id"), _following(data, page_token)

    async def _if_shown(self, url: str, params: dict[str, Any]) -> dict[str, Any] | None:
        try:
            return await self._get(url, params)
        except (ConnectorContentError, ConnectorPermissionError):
            return None

    async def start_of_changes(self, drive_id: str = "") -> str:
        """The end of the change log of the account, or of one shared drive."""
        params = {"supportsAllDrives": "true"} | ({"driveId": drive_id} if drive_id else {})
        data = await self._get(f"{_ROOT}/changes/startPageToken", params)
        token = data.get("startPageToken")
        if not token:
            raise ConnectorProviderUnavailableError("Google Drive left out the change position.")
        return str(token)

    async def list_changes(
        self, *, token: str, page_size: int, all_drives: bool, drive_id: str = ""
    ) -> tuple[list[dict[str, Any]], str, bool]:
        """One page of changes, where to go on, and whether it was the last page."""
        params: dict[str, Any] = {
            "pageToken": token,
            "pageSize": min(page_size, _MAX_PAGE_SIZE),
            "includeRemoved": "true",
            # A file that only moved to another drive then still comes with its new state.
            "includeCorpusRemovals": "true",
            "supportsAllDrives": "true",
            "fields": (
                "nextPageToken,newStartPageToken,"
                f"changes(changeType,removed,fileId,driveId,"
                f"drive({_DRIVE}),file({_FILE}))"
            ),
        }
        if all_drives:
            params["includeItemsFromAllDrives"] = "true"
        if drive_id:
            params["driveId"] = drive_id
        data = await self._get(f"{_ROOT}/changes", params)
        following = _following(data, token)
        last = following is None
        following = following or data.get("newStartPageToken")
        if not following:
            raise ConnectorProviderUnavailableError("Google Drive left out the change position.")
        return _entries(data, "changes", "changeType"), str(following), last

    async def place_of(self, file_id: str) -> dict[str, Any] | None:
        """Id, parents, and drive of a folder, or None when it is hidden."""
        params = {"fields": "id,parents,driveId", "supportsAllDrives": "true"}
        return await self._if_shown(f"{FILES_URL}/{file_id}", params)

    async def download(self, path: str, params: dict[str, Any]) -> bytes | None:
        """The bytes of a file, or None when there are too many."""
        content = bytearray()
        try:
            async with (
                httpx.AsyncClient(timeout=self._timeout) as client,
                client.stream(
                    "GET", f"{FILES_URL}/{path}", params=params, headers=self._headers
                ) as response,
            ):
                async for chunk in response.aiter_bytes():
                    content += chunk
                    if len(content) > MAX_DOWNLOAD_BYTES:
                        return None
        except httpx.TransportError as exc:
            raise _unreachable(exc) from exc
        raise_for_status(
            httpx.Response(response.status_code, headers=_plain(response), content=bytes(content))
        )
        return bytes(content)


def _plain(response: httpx.Response) -> dict[str, str]:
    """The headers without the encoding, which reading the body has undone."""
    skipped = {"content-encoding", "content-length", "transfer-encoding"}
    return {name: value for name, value in response.headers.items() if name.lower() not in skipped}


def _unreachable(exc: Exception) -> ConnectorProviderUnavailableError:
    return ConnectorProviderUnavailableError(
        f"Google Drive could not be reached ({type(exc).__name__})."
    )


def _entries(data: dict[str, Any], name: str, needed: str) -> list[dict[str, Any]]:
    rows = data.get(name, [])
    if not isinstance(rows, list):
        raise ConnectorProviderUnavailableError("Google Drive sent an unreadable list.")
    return [row for row in rows if isinstance(row, dict) and row.get(needed)]


def _following(data: dict[str, Any], asked: str | None) -> str | None:
    token = data.get("nextPageToken")
    if token and token == asked:
        raise ConnectorProviderUnavailableError("Google Drive repeats the same page.")
    return str(token) if token else None
