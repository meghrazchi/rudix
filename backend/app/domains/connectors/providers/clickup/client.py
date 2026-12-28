"""ClickUp REST calls: GET only, fixed host, bounded answers, errors of the connector contract.

The token goes to ``api.clickup.com`` only. Redirects are refused and no address of an answer
is followed with the token. Files come from ClickUp's attachment host without the token.
"""

from __future__ import annotations

import re
import time
from collections.abc import Mapping
from types import TracebackType
from typing import Any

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

API = "https://api.clickup.com/api"
MAX_JSON_BYTES = 30 * 1024 * 1024
_TIMEOUT = httpx.Timeout(30.0, connect=10.0)
_FILE_HOST = re.compile(r"(?:[a-z0-9-]+\.)+clickup-attachments\.com")
# Documented codes for a token that is not (or no longer) valid for the Workspace.
_SIGN_IN_CODES = re.compile(r"OAUTH_\d+")
Params = Mapping[str, str | int | list[str]]


class ClickUpNotFoundError(ConnectorPermissionError):
    """404: the object does not exist, or ClickUp does not show it."""


class ClickUpDeniedError(ConnectorPermissionError):
    """The signed-in person may not read this object."""


def _wait_seconds(headers: httpx.Headers) -> int:
    """``X-RateLimit-Reset`` is the Unix time at which calls are allowed again."""
    reset = headers.get("x-ratelimit-reset", "")
    if reset.isdigit():
        return min(max(1, int(reset) - int(time.time())), 3600)
    return parse_retry_after(headers, default_seconds=60)


def _error_code(body: bytes) -> str:
    try:
        answer = read_json(body)
    except ValueError:
        return ""
    return str(answer.get("ECODE") or "") if isinstance(answer, dict) else ""


def _raise_for_status(status: int, headers: httpx.Headers, body: bytes) -> None:
    if status == 200:
        return
    if status == 429:
        raise ConnectorRateLimitError(
            "ClickUp asks to wait before more calls.", retry_after_seconds=_wait_seconds(headers)
        )
    if status == 401:
        code = _error_code(body)
        if not code or _SIGN_IN_CODES.fullmatch(code):
            raise ConnectorAuthError("ClickUp rejected the sign-in; connect again.")
        raise ClickUpDeniedError("ClickUp denied access to an object.")
    if status == 403:
        raise ClickUpDeniedError("ClickUp denied access to an object.")
    if status == 404:
        raise ClickUpNotFoundError("ClickUp did not find an object.")
    if status >= 500 or status in {408, 425}:
        raise ConnectorProviderUnavailableError(f"ClickUp is unavailable (status {status}).")
    raise ConnectorContentError(f"ClickUp answered with status {status}.")


def rows(answer: Mapping[str, Any], name: str) -> list[dict[str, Any]]:
    """A list of the answer. A missing one is an error: half a list would look complete."""
    found = answer.get(name)
    if not isinstance(found, list) or not all(isinstance(row, dict) for row in found):
        raise ConnectorProviderUnavailableError("ClickUp sent an answer without its list.")
    return found


class ClickUpClient:
    def __init__(self, token: str, *, transport: httpx.AsyncBaseTransport | None = None) -> None:
        if not token:
            raise ConnectorAuthError("The ClickUp connection has no access token.")
        self._headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
        self._http = httpx.AsyncClient(
            transport=transport, timeout=_TIMEOUT, follow_redirects=False
        )
        # Counted so that one sync page stays within the limit per minute.
        self.calls = 0

    async def __aenter__(self) -> ClickUpClient:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        await self._http.aclose()

    async def _read(
        self, url: str, params: Params | None, headers: dict[str, str], max_bytes: int
    ) -> tuple[int, httpx.Headers, bytes]:
        body = bytearray()
        try:
            async with self._http.stream(
                "GET", url, params=dict(params) if params else None, headers=headers
            ) as response:
                async for chunk in response.aiter_bytes():
                    body += chunk
                    if len(body) > max_bytes:
                        raise ConnectorContentError("A ClickUp answer is larger than the limit.")
                return response.status_code, response.headers, bytes(body)
        except httpx.HTTPError as exc:
            raise ConnectorProviderUnavailableError(
                f"ClickUp could not be reached ({type(exc).__name__})."
            ) from None

    async def get(self, path: str, params: Params | None = None) -> Any:
        self.calls += 1
        status, headers, body = await self._read(
            f"{API}{path}", params, self._headers, MAX_JSON_BYTES
        )
        _raise_for_status(status, headers, body)
        try:
            return read_json(body)
        except ValueError:
            raise ConnectorProviderUnavailableError("ClickUp sent an unreadable answer.") from None

    async def get_object(self, path: str, params: Params | None = None) -> dict[str, Any]:
        answer = await self.get(path, params)
        if not isinstance(answer, dict):
            raise ConnectorProviderUnavailableError("ClickUp sent an answer of the wrong form.")
        return answer

    async def download(self, url: object, *, max_bytes: int) -> bytes:
        """A file from ClickUp's attachment host; the token is never sent there."""
        try:
            target = httpx.URL(str(url or ""))
        except httpx.InvalidURL:
            target = httpx.URL("")
        if (
            target.scheme != "https"
            or target.port is not None
            or target.userinfo
            or _FILE_HOST.fullmatch(target.host) is None
        ):
            raise ConnectorContentError("ClickUp gave no usable address for a file.")
        status, headers, body = await self._read(str(target), None, {}, max_bytes)
        if status == 429:
            raise ConnectorRateLimitError(
                "ClickUp asks to wait before more calls.",
                retry_after_seconds=_wait_seconds(headers),
            )
        if status >= 500 or status in {408, 425}:
            raise ConnectorProviderUnavailableError(f"ClickUp files are unavailable ({status}).")
        if status != 200:  # also a redirect, or a Workspace that asks for a login for files
            raise ConnectorContentError(f"A ClickUp file could not be read (status {status}).")
        return body
