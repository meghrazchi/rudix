"""Box HTTP calls: error mapping, marker paging, and the download redirect."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from types import TracebackType
from typing import Any
from urllib.parse import urlsplit

import httpx

from app.domains.connectors.sdk.rate_limits import parse_retry_after
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
    ConnectorRateLimitError,
)

API_BASE = "https://api.box.com/2.0"
_DOWNLOAD_DOMAIN = ".boxcloud.com"
_TIMEOUT = 30.0
_MAX_REDIRECTS = 3
_MAX_DOWNLOAD_ATTEMPTS = 3
_MAX_DOWNLOAD_WAIT_SECONDS = 10

Sleep = Callable[[float], Awaitable[None]]


class BoxNotFoundError(ConnectorContentError):
    """The file, folder, or group is gone or hidden from this account."""


class BoxRequestError(ConnectorContentError):
    """Box refused the request itself (400 and other client errors)."""


def raise_for_status(response: httpx.Response) -> None:
    status = response.status_code
    if status < 300:
        return
    if status == 429:
        wait = parse_retry_after(response.headers)
        raise ConnectorRateLimitError(
            f"Box rate limit; retry after {wait}s", retry_after_seconds=wait
        )
    if status == 401:
        raise ConnectorAuthError("Box rejected the access token")
    if status == 403:
        raise ConnectorPermissionError("Box denied access (403)")
    if status == 404:
        raise BoxNotFoundError("Box item was not found")
    if status >= 500 or status < 400:
        raise ConnectorProviderUnavailableError(f"Box returned {status}")
    raise BoxRequestError(f"Box refused the request ({status})")


def _download_url(location: str) -> str:
    """``location`` when it is an https address on a Box download host."""
    parts = urlsplit(location)
    host = (parts.hostname or "").lower()
    try:
        port = parts.port
    except ValueError:
        port = -1
    if (
        parts.scheme != "https"
        or not host.endswith(_DOWNLOAD_DOMAIN)
        or port not in (None, 443)
        or parts.username is not None
        or parts.password is not None
        or "\\" in location
    ):
        raise ConnectorContentError("Box download points to an unexpected host")
    return location


class BoxClient:
    """One access token; use as an async context manager."""

    def __init__(
        self,
        access_token: str,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        sleep: Sleep = asyncio.sleep,
    ) -> None:
        if not access_token:
            raise ConnectorAuthError("Box credential has no access token")
        self._auth = {"Authorization": f"Bearer {access_token}"}
        self._sleep = sleep
        # No default authorization header: download hosts must not receive the token.
        self._http = httpx.AsyncClient(
            transport=transport, timeout=_TIMEOUT, follow_redirects=False
        )

    async def __aenter__(self) -> BoxClient:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        await self._http.aclose()

    async def get(self, path: str, params: dict[str, str | int] | None = None) -> dict[str, Any]:
        """GET a path below the API base. Callers validate ids before putting them in."""
        try:
            response = await self._http.get(f"{API_BASE}{path}", params=params, headers=self._auth)
        except httpx.HTTPError as exc:
            raise ConnectorProviderUnavailableError("Box could not be reached") from exc
        raise_for_status(response)
        try:
            data = response.json()
        except ValueError as exc:
            raise ConnectorProviderUnavailableError("Box answer is not JSON") from exc
        if not isinstance(data, dict):
            raise ConnectorProviderUnavailableError("Box answer has an unexpected shape")
        return data

    async def marker_page(
        self, path: str, *, fields: str, limit: int, marker: str
    ) -> tuple[list[dict[str, Any]], str | None]:
        """One marker page: its entries and the next marker (None on the last page)."""
        params: dict[str, str | int] = {"fields": fields, "limit": limit, "usemarker": "true"}
        if marker:
            params["marker"] = marker
        data = await self.get(path, params)
        entries = data.get("entries")
        if not isinstance(entries, list):
            raise ConnectorProviderUnavailableError("Box page has no entries")
        following = str(data.get("next_marker") or "") or None
        if following is not None and following == marker:
            raise ConnectorProviderUnavailableError("Box repeated a paging marker")
        return [entry for entry in entries if isinstance(entry, dict)], following

    async def download(self, file_id: str, *, max_bytes: int) -> bytes:
        url = f"{API_BASE}/files/{file_id}/content"
        headers = self._auth
        redirects = attempts = 0
        while True:
            try:
                async with self._http.stream("GET", url, headers=headers) as response:
                    status = response.status_code
                    if status in (301, 302, 303, 307):
                        redirects += 1
                        if redirects > _MAX_REDIRECTS:
                            raise ConnectorContentError("Box download redirects too often")
                        url = _download_url(response.headers.get("location", ""))
                        headers = {}
                        continue
                    if status in (202, 429):
                        # The engine does not retry downloads, so wait out a short delay.
                        wait = parse_retry_after(response.headers)
                        attempts += 1
                        if attempts >= _MAX_DOWNLOAD_ATTEMPTS or wait > _MAX_DOWNLOAD_WAIT_SECONDS:
                            raise ConnectorRateLimitError(
                                "Box file is not ready", retry_after_seconds=wait
                            )
                        await self._sleep(wait)
                        continue
                    raise_for_status(response)
                    content = bytearray()
                    async for chunk in response.aiter_bytes():
                        content.extend(chunk)
                        if len(content) > max_bytes:
                            raise ConnectorContentError("Box file is larger than the limit")
                    return bytes(content)
            except httpx.HTTPError as exc:
                raise ConnectorProviderUnavailableError("Box download failed") from exc
