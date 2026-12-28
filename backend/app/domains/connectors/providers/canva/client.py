"""Canva Connect HTTP calls: one fixed API host, error mapping, and a limit on every answer.

The only POST starts an export job, which changes nothing in the account. Exported files are
read from Canva's download host without the token.
"""

from __future__ import annotations

from collections.abc import Mapping
from types import TracebackType
from typing import Any
from urllib.parse import urlsplit

import httpx

from app.domains.connectors.sdk.json_text import read_json
from app.domains.connectors.sdk.rate_limits import parse_retry_after
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
    ConnectorRateLimitError,
)

API_BASE = "https://api.canva.com/rest"
DOWNLOAD_HOST = "export-download.canva.com"
MAX_ANSWER_BYTES = 4 * 1024 * 1024
_TIMEOUT = 30.0
# Canva names no wait time. Export limits are counted over 5 minutes and over 24 hours.
_EXPORT_WAIT = 300
_QUOTA_WAIT = 3600
_EXPORTS = "/v1/exports"


class CanvaNotFoundError(ConnectorContentError):
    """The folder or design is gone or hidden from this account."""


class CanvaForbiddenError(ConnectorContentError):
    """This account may not read this one folder or design."""


class CanvaRefusedError(ConnectorContentError):
    """Canva did not accept this one request."""


def _error(body: bytes) -> tuple[str, str]:
    """The code and the message of an error. The message is only looked at, never passed on."""
    try:
        data = read_json(body)
    except ValueError:
        return "", ""
    if not isinstance(data, dict):
        return "", ""
    return str(data.get("code") or ""), str(data.get("message") or "")


def _raise_for(status: int, headers: httpx.Headers, body: bytes, wait: int) -> None:
    code, message = _error(body)
    if status == 429:
        # The limit of a day has the same code as a short one, only its message says "daily".
        if code == "quota_exceeded" or "daily" in message.lower():
            wait = _QUOTA_WAIT
        wait = parse_retry_after(headers, default_seconds=wait)
        raise ConnectorRateLimitError(
            f"Canva asks to wait {wait} seconds.", retry_after_seconds=wait
        )
    if status == 401:
        raise ConnectorAuthError("Canva does not accept the sign-in any more. Connect again.")
    if status == 403:
        if code == "missing_scope":
            raise ConnectorPermissionError(
                "The Canva sign-in lacks a permission. Check the scopes of the app and "
                "connect again."
            )
        raise CanvaForbiddenError("Canva does not let this account read an item.")
    if status == 404:
        raise CanvaNotFoundError("Canva does not have this item any more.")
    if status in (408, 425) or status >= 500 or status < 400:
        raise ConnectorProviderUnavailableError(f"Canva answered with status {status}.")
    raise CanvaRefusedError(f"Canva refused the request with status {status}.")


async def _read(response: httpx.Response, limit: int) -> bytes | None:
    """The body, or None when it is larger than ``limit``."""
    body = bytearray()
    async for chunk in response.aiter_bytes():
        body.extend(chunk)
        if len(body) > limit:
            return None
    return bytes(body)


def is_download_url(url: object) -> bool:
    if not isinstance(url, str):
        return False
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return False
    return (
        parts.scheme == "https"
        and port in (None, 443)
        and parts.username is None
        and parts.password is None
        and parts.hostname == DOWNLOAD_HOST
    )


class CanvaClient:
    """One access token; use as an async context manager."""

    def __init__(
        self, access_token: str, *, transport: httpx.AsyncBaseTransport | None = None
    ) -> None:
        if not access_token:
            raise ConnectorAuthError("The Canva sign-in is missing. Connect again.")
        self._token = access_token
        # No default headers: the token is added to API calls only.
        self._http = httpx.AsyncClient(
            transport=transport, timeout=_TIMEOUT, follow_redirects=False
        )

    async def __aenter__(self) -> CanvaClient:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        await self._http.aclose()

    async def get(self, path: str, params: Mapping[str, str | int] | None = None) -> dict[str, Any]:
        """A GET below the API host. Callers validate ids before using them in ``path``."""
        return await self._call("GET", path, params=params)

    async def start_export(self, design_id: str, file_type: str) -> dict[str, Any]:
        body = {"design_id": design_id, "format": {"type": file_type}}
        return await self._call("POST", _EXPORTS, body=body)

    async def _call(
        self,
        method: str,
        path: str,
        *,
        params: Mapping[str, str | int] | None = None,
        body: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        headers = {"Authorization": f"Bearer {self._token}"}
        try:
            async with self._http.stream(
                method,
                f"{API_BASE}{path}",
                params=dict(params) if params else None,
                json=body,
                headers=headers,
            ) as response:
                status, answer_headers = response.status_code, response.headers
                content = await _read(response, MAX_ANSWER_BYTES)
        except httpx.HTTPError as exc:
            raise ConnectorProviderUnavailableError("Canva could not be reached.") from exc
        if status != 200:
            wait = _EXPORT_WAIT if method == "POST" else 60
            _raise_for(status, answer_headers, content or b"", wait)
        try:
            data = read_json(content or b"")
        except ValueError as exc:
            raise ConnectorProviderUnavailableError("The answer of Canva is not JSON.") from exc
        if not isinstance(data, dict):
            raise ConnectorProviderUnavailableError("The answer of Canva has an unexpected form.")
        return data

    async def download(self, url: object, limit: int) -> bytes | None:
        """An exported file, without the token; None when it is larger than ``limit``."""
        if not is_download_url(url):
            raise ConnectorContentError("Canva named an unexpected address for a file.")
        try:
            async with self._http.stream("GET", str(url)) as response:
                # An address that ran out, or a redirect: a later export gives a new one.
                if response.status_code != 200:
                    raise ConnectorProviderUnavailableError("Canva cannot send the file now.")
                return await _read(response, limit)
        except httpx.HTTPError as exc:
            raise ConnectorProviderUnavailableError("Canva could not be reached.") from exc
