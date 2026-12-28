"""Asana REST calls: GET only, fixed host, bounded answers, errors of the connector contract.

The token goes to ``app.asana.com`` only. Redirects are refused, and paging uses the ``offset`` of
an answer; the addresses beside it are never followed. Files come from Asana's storage through
a signed address, without the token.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from types import TracebackType
from typing import Any

import httpx

from app.domains.connectors.providers.asana.config import is_gid
from app.domains.connectors.sdk.json_text import read_json
from app.domains.connectors.sdk.rate_limits import raise_for_rate_limit
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
)

API = "https://app.asana.com/api/1.0"
PAGE_SIZE = 100
MAX_JSON_BYTES = 40 * 1024 * 1024
_TIMEOUT = httpx.Timeout(30.0, connect=10.0)
_TEMPORARY = frozenset({408, 425})
_REGION = r"(?:[.-][a-z0-9-]+)?"
_FILE_HOST = re.compile(
    rf"(?:(?:[a-z0-9-]+\.)*s3{_REGION}\.amazonaws\.com|(?:[a-z0-9-]+\.)*asanausercontent\.com)"
)
Params = dict[str, str | int]


class AsanaNotFoundError(ConnectorPermissionError):
    """404: the object does not exist (any more). Missing rights are a 403."""


class AsanaStatusError(ConnectorContentError):
    """A status without a meaning of its own; the caller decides."""

    def __init__(self, status: int) -> None:
        super().__init__(f"Asana answered with status {status}")
        self.status = status


@dataclass(frozen=True)
class Page:
    entries: list[dict[str, Any]]
    offset: str | None


def gid_of(entry: object) -> str:
    """The id of an entry; an entry without one makes a list unusable."""
    gid = entry.get("gid") if isinstance(entry, dict) else None
    if not isinstance(gid, str) or not is_gid(gid):
        raise ConnectorContentError("Asana sent an entry without its id")
    return gid


def _raise_for_status(status: int, headers: httpx.Headers) -> None:
    if status == 200:
        return
    raise_for_rate_limit(status, headers)
    if status == 401:
        raise ConnectorAuthError("Asana rejected the sign-in; connect again")
    if status in {402, 403}:
        raise ConnectorPermissionError(
            "Asana denied access; the signed-in person must be able to open every chosen project"
        )
    if status == 404:
        raise AsanaNotFoundError("Asana did not find the resource")
    if status >= 500 or status in _TEMPORARY:
        raise ConnectorProviderUnavailableError(f"Asana is unavailable (status {status})")
    raise AsanaStatusError(status)


def _next_offset(answer: dict[str, Any]) -> str | None:
    if "next_page" not in answer:
        raise ConnectorContentError("Asana sent a list page that does not say if more follows")
    following = answer["next_page"]
    if following is None:
        return None
    offset = following.get("offset") if isinstance(following, dict) else None
    if not isinstance(offset, str) or not offset:
        raise ConnectorContentError("Asana announced another page without its position")
    return offset


class AsanaClient:
    def __init__(self, token: str, *, transport: httpx.AsyncBaseTransport | None = None) -> None:
        if not token:
            raise ConnectorAuthError("The Asana connection has no access token")
        self._headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
        self._http = httpx.AsyncClient(
            transport=transport, timeout=_TIMEOUT, follow_redirects=False
        )

    async def __aenter__(self) -> AsanaClient:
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
            async with self._http.stream("GET", url, params=params, headers=headers) as response:
                async for chunk in response.aiter_bytes():
                    body += chunk
                    if len(body) > max_bytes:
                        raise ConnectorContentError("An Asana answer is larger than the limit")
                return response.status_code, response.headers, bytes(body)
        except httpx.HTTPError as exc:
            raise ConnectorProviderUnavailableError(
                f"Asana could not be reached ({type(exc).__name__})"
            ) from None

    async def _answer(self, path: str, params: Params) -> dict[str, Any]:
        status, headers, body = await self._read(
            f"{API}{path}", params, self._headers, MAX_JSON_BYTES
        )
        _raise_for_status(status, headers)
        try:
            answer = read_json(body)
        except ValueError:
            raise ConnectorProviderUnavailableError("Asana sent an unreadable answer") from None
        if not isinstance(answer, dict):
            raise ConnectorContentError("Asana sent an answer without the expected fields")
        return answer

    async def get(self, path: str, *, fields: str) -> dict[str, Any]:
        data = (await self._answer(path, {"opt_fields": fields})).get("data")
        gid_of(data)
        return dict(data or {})

    async def get_page(
        self,
        path: str,
        params: Params | None = None,
        *,
        fields: str,
        limit: int = PAGE_SIZE,
        offset: str | None = None,
    ) -> Page:
        query: Params = {**(params or {}), "opt_fields": fields, "limit": limit}
        if offset:
            query["offset"] = offset
        answer = await self._answer(path, query)
        entries = answer.get("data")
        if not isinstance(entries, list):
            raise ConnectorContentError("Asana sent a list page without a list")
        for entry in entries:
            gid_of(entry)
        return Page(entries, _next_offset(answer))

    async def get_all(
        self, path: str, params: Params | None = None, *, fields: str, max_pages: int
    ) -> tuple[list[dict[str, Any]], bool]:
        """Every entry, and True when ``max_pages`` cut the list."""
        entries: list[dict[str, Any]] = []
        offset: str | None = None
        for _ in range(max_pages):
            page = await self.get_page(path, params, fields=fields, offset=offset)
            entries += page.entries
            if page.offset is None:
                return entries, False
            if page.offset == offset:
                raise ConnectorContentError("Asana sent the same page again and again")
            offset = page.offset
        return entries, True

    async def download(self, url: object, *, max_bytes: int) -> bytes:
        """A file from Asana's storage. The address is signed, so no token is sent."""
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
            raise ConnectorContentError("Asana gave no usable address for a file")
        status, headers, body = await self._read(str(target), None, {}, max_bytes)
        raise_for_rate_limit(status, headers)
        if status >= 500 or status in _TEMPORARY:
            raise ConnectorProviderUnavailableError(f"Asana files are unavailable ({status})")
        if status != 200:  # also a redirect or an address that ran out
            raise ConnectorContentError(f"An Asana file could not be read (status {status})")
        return body
