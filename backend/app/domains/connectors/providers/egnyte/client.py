"""Egnyte HTTP calls: one host per customer, GET only, limits, error mapping, size limit."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from types import TracebackType
from typing import Any
from urllib.parse import quote

import httpx

from app.domains.connectors.providers.egnyte.config import EgnyteConfig
from app.domains.connectors.sdk.json_text import read_json
from app.domains.connectors.sdk.rate_limits import parse_retry_after
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
    ConnectorRateLimitError,
)

_TIMEOUT = 30.0
_DAY = 86_400
# A wait this short (two calls per second are allowed) is not worth a pause of the whole run.
_SHORT_WAIT = 2
_SHORT_WAITS = 3
_DEFAULT_WAIT = 60


class EgnyteNotFoundError(ConnectorPermissionError):
    """Egnyte answered 404: gone, moved, or an event position it no longer keeps."""


class EgnyteClient:
    def __init__(
        self,
        config: EgnyteConfig,
        token: str,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._base = config.base_url
        self._headers = {"Authorization": f"Bearer {token}"}
        self._pause = False
        self._http = httpx.AsyncClient(
            timeout=_TIMEOUT, transport=transport, follow_redirects=False
        )

    async def __aenter__(self) -> EgnyteClient:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        await self._http.aclose()

    async def get(self, path: str, params: dict[str, Any] | None = None) -> dict[str, Any] | None:
        """A JSON object, or None for an answer without content (204)."""
        content = await self._read(path, params, max_bytes=None)
        if not content:
            return None
        try:
            data = read_json(content)
        except ValueError as exc:
            raise ConnectorProviderUnavailableError("Egnyte sent an unreadable answer") from exc
        if not isinstance(data, dict):
            raise ConnectorProviderUnavailableError("Egnyte sent an unexpected answer")
        return data

    async def require(self, path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        """Like ``get`` for calls that always have an answer."""
        data = await self.get(path, params)
        if data is None:
            raise ConnectorProviderUnavailableError("Egnyte sent an empty answer")
        return data

    async def download(self, file_id: str, max_bytes: int) -> bytes | None:
        """The current version, or None when it is larger than ``max_bytes``."""
        path = f"/pubapi/v1/fs-content/ids/file/{quote(file_id, safe='')}"
        try:
            return await self._read(path, None, max_bytes=max_bytes)
        except ConnectorPermissionError as exc:
            raise ConnectorContentError("The Egnyte file cannot be read") from exc

    async def _read(
        self, path: str, params: dict[str, Any] | None, *, max_bytes: int | None
    ) -> bytes | None:
        waits = 0
        while True:
            if self._pause:
                await asyncio.sleep(1)
            try:
                return await self._once(path, params, max_bytes)
            except ConnectorRateLimitError as exc:
                waits += 1
                if (exc.retry_after_seconds or 0) > _SHORT_WAIT or waits > _SHORT_WAITS:
                    raise
                await asyncio.sleep(exc.retry_after_seconds or 1)

    async def _once(
        self, path: str, params: dict[str, Any] | None, max_bytes: int | None
    ) -> bytes | None:
        try:
            async with self._http.stream(
                "GET", self._base + path, params=params, headers=self._headers
            ) as response:
                # The limit per second is used up: the next call waits for the next second.
                self._pause = _used_up(response, "Qps")
                if response.status_code == 204:
                    return b""
                if response.status_code != 200:
                    _raise_for_status(response)
                body = bytearray()
                async for chunk in response.aiter_bytes():
                    body.extend(chunk)
                    if max_bytes is not None and len(body) > max_bytes:
                        return None
        except httpx.HTTPError as exc:
            raise ConnectorProviderUnavailableError("Egnyte is unreachable") from exc
        return bytes(body)


def folder_path(path: str) -> str:
    """The address of a folder by its path, every part encoded on its own."""
    parts = "/".join(quote(part, safe="") for part in path.strip("/").split("/"))
    return f"/pubapi/v1/fs/{parts}"


def _used_up(response: httpx.Response, kind: str) -> bool:
    current = response.headers.get(f"X-Accesstoken-{kind}-Current", "")
    allotted = response.headers.get(f"X-Accesstoken-{kind}-Allotted", "")
    return current.isdecimal() and allotted.isdecimal() and int(current) >= int(allotted)


def _is_limit(response: httpx.Response) -> bool:
    """429, 409 (reading has no other conflict), or 403 that names a limit. Egnyte's pages
    describe all three."""
    if response.status_code in (409, 429):
        return True
    return response.status_code == 403 and (
        "OVER_" in response.headers.get("X-Mashery-Error-Code", "").upper()
        or "Retry-After" in response.headers
        or _used_up(response, "Quota")
    )


def _raise_for_status(response: httpx.Response) -> None:
    status = response.status_code
    if _is_limit(response):
        wait = _DEFAULT_WAIT
        if _used_up(response, "Quota"):
            now = datetime.now(UTC)
            # The count per day starts again at 00:00 UTC.
            wait = _DAY - (now.hour * 3600 + now.minute * 60 + now.second)
        raise ConnectorRateLimitError(
            "Egnyte's request limit is used up",
            retry_after_seconds=parse_retry_after(response.headers, default_seconds=wait),
        )
    if status == 401:
        raise ConnectorAuthError("Egnyte access is invalid or was revoked; connect again")
    if status == 403:
        raise ConnectorPermissionError(
            "Egnyte denied access; connect with the account of an Egnyte administrator"
        )
    if status == 404:
        raise EgnyteNotFoundError("Egnyte does not have what was asked for")
    if status >= 500 or status == 408 or 300 <= status < 400:
        raise ConnectorProviderUnavailableError(f"Egnyte answered with status {status}")
    raise ConnectorPermissionError("Egnyte rejected the request")
