"""HTTP calls to the Google Drive API v3: files, changes, downloads, and error mapping."""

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
_FILE = (
    "id,name,mimeType,parents,modifiedTime,createdTime,"
    "webViewLink,owners,permissions,size,md5Checksum,trashed,driveId"
)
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

    async def start_of_changes(self) -> str:
        data = await self._get(f"{_ROOT}/changes/startPageToken", {"supportsAllDrives": "true"})
        token = data.get("startPageToken")
        if not token:
            raise ConnectorProviderUnavailableError("Google Drive left out the change position.")
        return str(token)

    async def list_changes(
        self, *, token: str, page_size: int, all_drives: bool
    ) -> tuple[list[dict[str, Any]], str, bool]:
        """One page of changes, where to go on, and whether it was the last page."""
        params: dict[str, Any] = {
            "pageToken": token,
            "pageSize": min(page_size, _MAX_PAGE_SIZE),
            "includeRemoved": "true",
            "supportsAllDrives": "true",
            "fields": (
                "nextPageToken,newStartPageToken,"
                f"changes(changeType,removed,fileId,driveId,file({_FILE}))"
            ),
        }
        if all_drives:
            params["includeItemsFromAllDrives"] = "true"
        data = await self._get(f"{_ROOT}/changes", params)
        following = _following(data, token)
        last = following is None
        following = following or data.get("newStartPageToken")
        if not following:
            raise ConnectorProviderUnavailableError("Google Drive left out the change position.")
        return _entries(data, "changes", "changeType"), str(following), last

    async def place_of(self, file_id: str) -> dict[str, Any] | None:
        """Id and parents of a folder, or None when it is hidden."""
        params = {"fields": "id,parents", "supportsAllDrives": "true"}
        try:
            return await self._get(f"{FILES_URL}/{file_id}", params)
        except (ConnectorContentError, ConnectorPermissionError):
            return None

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
