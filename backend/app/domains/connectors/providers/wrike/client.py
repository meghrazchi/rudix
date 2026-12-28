"""Wrike REST calls: GET only, official hosts, bounded answers, errors of the connector contract.

The token goes to the checked Wrike host only. Redirects are refused, except for the file of an
attachment, which is then fetched without the token.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from types import TracebackType
from typing import Any

import httpx

from app.domains.connectors.providers.wrike.config import checked_host
from app.domains.connectors.sdk.json_text import read_json
from app.domains.connectors.sdk.rate_limits import raise_for_rate_limit
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
)

MAX_JSON_BYTES = 30 * 1024 * 1024
_TIMEOUT = httpx.Timeout(30.0, connect=10.0)
_TEMPORARY = frozenset({408, 425})
_REDIRECTS = frozenset({301, 302, 303, 307, 308})
_FILE_HOST = re.compile(
    r"(?:[a-z0-9-]+\.)*wrike\.com|(?:[a-z0-9-]+\.)*s3(?:[.-][a-z0-9-]+)?\.amazonaws\.com"
)
Params = dict[str, str | int]


class WrikeNotFoundError(ConnectorPermissionError):
    """404: the object does not exist (any more)."""


class WrikeRejectedError(ConnectorContentError):
    """400, 410, 422 and the like: this request cannot be answered."""


class WrikeTooLargeError(ConnectorContentError):
    """An answer over the size limit; a smaller page may fit."""


@dataclass(frozen=True)
class Page:
    entries: list[dict[str, Any]]
    token: str | None


def _raise_for_status(status: int, headers: httpx.Headers) -> None:
    if status == 200:
        return
    raise_for_rate_limit(status, headers)
    if status == 401:
        raise ConnectorAuthError("Wrike rejected the sign-in; connect again")
    if status in {402, 403}:
        raise ConnectorPermissionError(
            "Wrike denied access; the signed-in person must be able to open what you chose"
        )
    if status == 404:
        raise WrikeNotFoundError("Wrike did not find the resource")
    if status >= 500 or status in _TEMPORARY:
        raise ConnectorProviderUnavailableError(f"Wrike is unavailable (status {status})")
    raise WrikeRejectedError(f"Wrike answered with status {status}")


class WrikeClient:
    def __init__(
        self, credential: dict, *, transport: httpx.AsyncBaseTransport | None = None
    ) -> None:
        token = str(credential.get("access_token") or "")
        if not token:
            raise ConnectorAuthError("The Wrike connection has no access token")
        self.host = checked_host(credential)
        self.calls = 0
        self._headers = {"Authorization": f"bearer {token}", "Accept": "application/json"}
        self._http = httpx.AsyncClient(
            transport=transport, timeout=_TIMEOUT, follow_redirects=False
        )

    async def __aenter__(self) -> WrikeClient:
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
        self.calls += 1
        body = bytearray()
        try:
            async with self._http.stream("GET", url, params=params, headers=headers) as response:
                async for chunk in response.aiter_bytes():
                    body += chunk
                    if len(body) > max_bytes:
                        raise WrikeTooLargeError("A Wrike answer is larger than the limit")
                return response.status_code, response.headers, bytes(body)
        except httpx.HTTPError as exc:
            raise ConnectorProviderUnavailableError(
                f"Wrike could not be reached ({type(exc).__name__})"
            ) from None

    async def page(self, path: str, params: Params | None = None) -> Page:
        status, headers, body = await self._read(
            f"https://{self.host}/api/v4{path}", params, self._headers, MAX_JSON_BYTES
        )
        _raise_for_status(status, headers)
        try:
            answer = read_json(body)
        except ValueError:
            raise ConnectorProviderUnavailableError("Wrike sent an unreadable answer") from None
        entries = answer.get("data") if isinstance(answer, dict) else None
        if not isinstance(entries, list) or not all(isinstance(entry, dict) for entry in entries):
            raise ConnectorContentError("Wrike sent an answer without its list")
        token = answer.get("nextPageToken")
        if token is not None and (not isinstance(token, str) or not token):
            raise ConnectorContentError("Wrike announced another page without its position")
        return Page(entries, token)

    async def entries(self, path: str, params: Params | None = None) -> list[dict[str, Any]]:
        """A list that Wrike sends in one answer; a further page would mean it is cut."""
        page = await self.page(path, params)
        if page.token is not None:
            raise ConnectorContentError("Wrike cut a list that should be complete")
        return page.entries

    async def one(self, path: str, params: Params | None = None) -> dict[str, Any]:
        entries = await self.entries(path, params)
        if not entries:
            raise WrikeNotFoundError("Wrike did not find the resource")
        return entries[0]

    async def download(self, path: str, *, max_bytes: int) -> bytes:
        status, headers, body = await self._read(
            f"https://{self.host}/api/v4{path}", None, self._headers, max_bytes
        )
        if status in _REDIRECTS:
            status, headers, body = await self._file(headers.get("location"), max_bytes)
            if status != 200:  # also a second redirect or an address that ran out
                raise ConnectorContentError(f"A Wrike file could not be read (status {status})")
        _raise_for_status(status, headers)
        return body

    async def _file(self, url: str | None, max_bytes: int) -> tuple[int, httpx.Headers, bytes]:
        """The storage behind a file. No token goes there."""
        # httpx has already refused a ``Location`` that is no address at all.
        target = httpx.URL(url or "")
        if (
            target.scheme != "https"
            or target.port is not None
            or target.userinfo
            or _FILE_HOST.fullmatch(target.host) is None
        ):
            raise ConnectorContentError("Wrike gave no usable address for a file")
        status, headers, body = await self._read(str(target), None, {}, max_bytes)
        raise_for_rate_limit(status, headers)
        if status >= 500 or status in _TEMPORARY:
            raise ConnectorProviderUnavailableError(f"Wrike files are unavailable ({status})")
        return status, headers, body
