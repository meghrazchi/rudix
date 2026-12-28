"""Figma HTTP calls: GET only, one fixed host, error mapping, and a limit on every answer."""

from __future__ import annotations

from types import TracebackType
from typing import Any

import httpx

from app.domains.connectors.sdk.json_text import NestedTooDeeplyError, read_json
from app.domains.connectors.sdk.rate_limits import parse_retry_after
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
    ConnectorRateLimitError,
)

API_BASE = "https://api.figma.com"
_TIMEOUT = 60.0
MAX_ANSWER_BYTES = 8 * 1024 * 1024


class FigmaNotFoundError(ConnectorContentError):
    """The team, folder, or file is gone or hidden from this account."""


class FigmaTooLargeError(ConnectorContentError):
    """More than one answer may hold. Figma itself says so with a 400."""


def _rate_limit(headers: httpx.Headers) -> ConnectorRateLimitError:
    wait = parse_retry_after(headers)
    if headers.get("x-figma-rate-limit-type", "").lower() == "low":
        text = (
            "Figma allows a View or Collab seat only a few calls. Sign in with an account that "
            "has a Dev or Full seat."
        )
    else:
        text = f"Figma asks to wait {wait} seconds."
    return ConnectorRateLimitError(text, retry_after_seconds=wait)


def decode(content: bytes) -> dict[str, Any]:
    try:
        data = read_json(content)
    except NestedTooDeeplyError as exc:
        raise ConnectorContentError("A Figma file is nested too deeply to be read.") from exc
    except ValueError as exc:
        raise ConnectorProviderUnavailableError("The answer of Figma is not JSON.") from exc
    if not isinstance(data, dict):
        raise ConnectorProviderUnavailableError("The answer of Figma has an unexpected form.")
    return data


def rows(data: dict[str, Any], field: str) -> list[dict[str, Any]]:
    """The list in ``field``. A missing list is an error: it must not look like an empty one."""
    found = data.get(field)
    if not isinstance(found, list) or not all(isinstance(row, dict) for row in found):
        raise ConnectorProviderUnavailableError(f"The answer of Figma has no list of {field}.")
    return found


class FigmaClient:
    """One access token; use as an async context manager."""

    def __init__(
        self, access_token: str, *, transport: httpx.AsyncBaseTransport | None = None
    ) -> None:
        if not access_token:
            raise ConnectorAuthError("The Figma sign-in has no access token.")
        self._http = httpx.AsyncClient(
            transport=transport,
            timeout=_TIMEOUT,
            follow_redirects=False,
            headers={"Authorization": f"Bearer {access_token}"},
        )

    async def __aenter__(self) -> FigmaClient:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        await self._http.aclose()

    async def read(
        self,
        path: str,
        params: dict[str, str | int] | None = None,
        *,
        max_bytes: int = MAX_ANSWER_BYTES,
    ) -> bytes:
        """The answer to a GET below the API host. Callers validate ids before using them."""
        status, headers, content = await self._send(path, params, max_bytes)
        if status == 200:
            return content
        if status == 429:
            raise _rate_limit(headers)
        if status == 403:
            # Figma answers 403 both to a lost sign-in and to a missing permission.
            if (await self._send("/v1/me", None, MAX_ANSWER_BYTES))[0] in (401, 403):
                raise ConnectorAuthError("Figma does not accept the sign-in any more.")
            raise ConnectorPermissionError("Figma does not let this account read a chosen item.")
        if status == 401:
            raise ConnectorAuthError("Figma does not accept the sign-in any more.")
        if status == 404:
            raise FigmaNotFoundError("Figma does not have this item any more.")
        if status in (400, 413):
            raise FigmaTooLargeError("Figma refused to send this item, it may be too large.")
        if status in (408, 425) or status >= 500 or status < 400:
            raise ConnectorProviderUnavailableError(f"Figma answered with status {status}.")
        raise ConnectorContentError(f"Figma refused the request with status {status}.")

    async def get(self, path: str, params: dict[str, str | int] | None = None) -> dict[str, Any]:
        return decode(await self.read(path, params))

    async def _send(
        self, path: str, params: dict[str, str | int] | None, max_bytes: int
    ) -> tuple[int, httpx.Headers, bytes]:
        content = bytearray()
        try:
            async with self._http.stream("GET", f"{API_BASE}{path}", params=params) as response:
                if response.status_code == 200:
                    async for chunk in response.aiter_bytes():
                        content.extend(chunk)
                        if len(content) > max_bytes:
                            raise FigmaTooLargeError("An item in Figma is too large to be read.")
                return response.status_code, response.headers, bytes(content)
        except httpx.HTTPError as exc:
            raise ConnectorProviderUnavailableError("Figma could not be reached.") from exc
