"""Miro HTTP calls: GET only, error mapping, and a limit on every answer.

The token goes to ``api.miro.com`` only. Files are read without it from a Miro host.
"""

from __future__ import annotations

import math
import re
import time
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

API_HOST = "api.miro.com"
API_BASE = f"https://{API_HOST}"
_FILE_HOST_SUFFIX = ".miro.com"
_TIMEOUT = 60.0
MAX_ANSWER_BYTES = 8 * 1024 * 1024
_MAX_WAIT = 3600
# The documented form is ``resources/{id}``; some answers name the kind in between.
_RESOURCE = re.compile(r"(?:documents/)?[A-Za-z0-9_-]+")


class MiroNotFoundError(ConnectorContentError):
    """The board or item is gone or hidden from this account."""


class MiroRefusedError(ConnectorContentError):
    """The board or item is there, or may be, but its answer cannot be used."""


def _wait(headers: httpx.Headers) -> int:
    """Miro names the moment at which the credits are back."""
    try:
        seconds = math.ceil(float(headers["x-ratelimit-reset"]) - time.time())
    except (KeyError, ValueError, OverflowError):
        return parse_retry_after(headers)
    return min(max(seconds, 1), _MAX_WAIT)


def _fail(status: int, headers: httpx.Headers) -> Exception:
    if status == 401:
        return ConnectorAuthError("Miro does not accept the sign-in any more. Sign in again.")
    if status == 403:
        return ConnectorPermissionError("Miro does not let this account read a chosen item.")
    if status == 404:
        return MiroNotFoundError("Miro does not have this item any more.")
    if status == 429:
        wait = _wait(headers)
        return ConnectorRateLimitError(
            f"Miro asks to wait {wait} seconds.", retry_after_seconds=wait
        )
    if status in (408, 425) or status >= 500 or status < 400:
        return ConnectorProviderUnavailableError(f"Miro answered with status {status}.")
    return MiroRefusedError(f"Miro refused the request with status {status}.")


async def _read(
    http: httpx.AsyncClient, url: str, params: dict[str, str | int] | None, limit: int
) -> bytes:
    content = bytearray()
    try:
        async with http.stream("GET", url, params=params) as response:
            if response.status_code != 200:
                raise _fail(response.status_code, response.headers)
            async for chunk in response.aiter_bytes():
                content.extend(chunk)
                if len(content) > limit:
                    raise MiroRefusedError("An answer of Miro is too large to be read.")
    except httpx.HTTPError as exc:
        raise ConnectorProviderUnavailableError("Miro could not be reached.") from exc
    return bytes(content)


def rows(data: dict[str, Any], field: str = "data") -> list[dict[str, Any]]:
    """The list in ``field``. A missing list is an error: it must not look like an empty one."""
    found = data.get(field)
    if not isinstance(found, list) or not all(isinstance(row, dict) for row in found):
        raise ConnectorProviderUnavailableError("The answer of Miro has no list.")
    return found


def _is_file_address(address: str) -> bool:
    try:
        parts = urlsplit(address)
        port = parts.port
    except ValueError:
        return False
    host = parts.hostname or ""
    return (
        parts.scheme == "https"
        and port in (None, 443)
        and parts.username is None
        and host.endswith(_FILE_HOST_SUFFIX)
        and "\\" not in address
    )


class MiroClient:
    """One access token; use as an async context manager."""

    def __init__(
        self, access_token: str, *, transport: httpx.AsyncBaseTransport | None = None
    ) -> None:
        if not access_token:
            raise ConnectorAuthError("The Miro sign-in has no access token. Sign in again.")
        self._transport = transport
        self._http = httpx.AsyncClient(
            transport=transport,
            timeout=_TIMEOUT,
            follow_redirects=False,
            headers={"Authorization": f"Bearer {access_token}", "Accept": "application/json"},
        )

    async def __aenter__(self) -> MiroClient:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        await self._http.aclose()

    async def get(self, path: str, params: dict[str, str | int] | None = None) -> dict[str, Any]:
        """The JSON object behind a path below the API host. Callers validate ids."""
        content = await _read(self._http, f"{API_BASE}{path}", params, MAX_ANSWER_BYTES)
        try:
            data = read_json(content)
        except ValueError as exc:
            raise ConnectorProviderUnavailableError("The answer of Miro is not JSON.") from exc
        if not isinstance(data, dict):
            raise ConnectorProviderUnavailableError("The answer of Miro has an unexpected form.")
        return data

    async def resource(self, address: str, board_path: str) -> str:
        """The short-lived file address behind the resource address of an item of a board."""
        parts = urlsplit(address)
        prefix = f"{board_path}/resources/"
        name = parts.path.removeprefix(prefix)
        if (
            parts.scheme != "https"
            or parts.netloc != API_HOST
            or not parts.path.startswith(prefix)
            or _RESOURCE.fullmatch(name) is None
        ):
            raise ConnectorContentError("Miro named an unexpected address for a file.")
        data = await self.get(parts.path, {"redirect": "false"})
        return str(data.get("url") or "")

    async def download(self, address: str, max_bytes: int) -> bytes:
        """A file from a Miro host, without the token and without following redirects."""
        if not _is_file_address(address):
            raise ConnectorContentError("A Miro file is not served by Miro, so it is not read.")
        async with httpx.AsyncClient(
            transport=self._transport, timeout=_TIMEOUT, follow_redirects=False
        ) as plain:
            try:
                return await _read(plain, address, None, max_bytes)
            except (ConnectorAuthError, ConnectorPermissionError, MiroNotFoundError) as exc:
                # The file host refused its own short-lived address, not the sign-in.
                raise ConnectorContentError("A Miro file could not be read.") from exc
