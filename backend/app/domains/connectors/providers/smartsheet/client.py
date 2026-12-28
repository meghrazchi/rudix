"""Smartsheet REST calls: GET only, the three regional hosts, bounded answers, typed errors.

The token goes to ``api.smartsheet.{com,eu,au}`` only. Redirects are refused and paging uses
page numbers and ``lastKey``, never an address of an answer. Attached files are read from the
short-lived address Smartsheet names, without the token.
"""

from __future__ import annotations

import re
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from typing import Any

import httpx

from app.domains.connectors.providers.smartsheet.config import region_of
from app.domains.connectors.sdk.json_text import read_json
from app.domains.connectors.sdk.rate_limits import parse_retry_after
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
    ConnectorRateLimitError,
)

TIMEOUT = httpx.Timeout(60.0, connect=10.0)
MAX_ANSWER_BYTES = 40 * 1024 * 1024
MAX_PAGES = 200
# The documented minimum of the ``lastKey`` lists.
MAX_ITEMS = 100
_TEMPORARY = frozenset({408, 425})
# 4001: maintenance, 4002: server timeout, 4004: two calls on one object at once.
_TEMPORARY_CODES = frozenset({4001, 4002, 4004})
_SIGN_IN_CODES = frozenset({1001, 1002, 1003})
_FILE_HOST = re.compile(r"(?:[a-z0-9-]+\.)*(?:amazonaws\.com|smartsheet\.(?:com|eu|au))")

Params = dict[str, str | int]


class SmartsheetNotFoundError(ConnectorPermissionError):
    """404: the object does not exist (any more)."""


class SmartsheetNoAccessError(ConnectorPermissionError):
    """403 without a missing scope: this account may not read the object."""


class SmartsheetClient:
    def __init__(self, http: httpx.AsyncClient, token: str, region: str) -> None:
        self._http = http
        self._token = token
        self.region = region
        self._api = f"https://api.smartsheet.{region}/2.0"

    async def _read(
        self, url: str, params: Params | None, headers: dict[str, str], max_bytes: int
    ) -> tuple[int, httpx.Headers, bytes | None]:
        """Status, headers, and body; the body is None when it is larger than ``max_bytes``."""
        body = bytearray()
        try:
            async with self._http.stream("GET", url, params=params, headers=headers) as response:
                async for chunk in response.aiter_bytes():
                    body += chunk
                    if len(body) > max_bytes:
                        return response.status_code, response.headers, None
                return response.status_code, response.headers, bytes(body)
        except httpx.HTTPError as exc:
            raise ConnectorProviderUnavailableError("Smartsheet could not be reached.") from exc

    async def get(self, path: str, params: Params | None = None) -> dict[str, Any]:
        headers = {"Authorization": f"Bearer {self._token}", "Accept": "application/json"}
        status, answer_headers, body = await self._read(
            f"{self._api}{path}", params, headers, MAX_ANSWER_BYTES
        )
        if body is None:
            raise ConnectorContentError("A Smartsheet answer is larger than the limit.")
        try:
            answer = read_json(body)
        except ValueError:
            answer = None
        if status != 200:
            _raise(status, answer_headers, answer if isinstance(answer, dict) else {})
        if not isinstance(answer, dict):
            raise ConnectorProviderUnavailableError("Smartsheet sent an unreadable answer.")
        return answer

    async def numbered(
        self, path: str, params: Params | None = None, *, page_size: int = 100
    ) -> list[dict[str, Any]]:
        """Every entry of a list with page numbers."""
        found: list[dict[str, Any]] = []
        for page in range(1, MAX_PAGES + 1):
            query = {**(params or {}), "page": page, "pageSize": page_size}
            answer = await self.get(path, query)
            found += entries(answer, "data")
            total = answer.get("totalPages")
            if not isinstance(total, int):
                raise ConnectorProviderUnavailableError("Smartsheet did not say where a list ends.")
            if page >= total:
                return found
        raise ConnectorProviderUnavailableError("A Smartsheet list does not end.")

    async def keyed(
        self, path: str, params: Params | None = None, *, name: str = "data"
    ) -> list[dict[str, Any]]:
        """Every entry of a list with ``lastKey`` tokens; an empty page does not end it."""
        found: list[dict[str, Any]] = []
        used: set[str] = set()
        query: Params = {**(params or {}), "maxItems": MAX_ITEMS}
        for _ in range(MAX_PAGES):
            answer = await self.get(path, query)
            found += entries(answer, name)
            key = answer.get("lastKey")
            if not key:
                return found
            if not isinstance(key, str) or key in used:
                raise ConnectorProviderUnavailableError("Smartsheet repeats a page of a list.")
            used.add(key)
            query = {**query, "lastKey": key}
        raise ConnectorProviderUnavailableError("A Smartsheet list does not end.")

    async def download(self, url: object, max_bytes: int) -> bytes | None:
        """A file from the signed address, or None when it is larger than ``max_bytes``."""
        if not is_file_url(url):
            raise ConnectorContentError("Smartsheet named an unexpected address for a file.")
        status, _, body = await self._read(str(url), None, {}, max_bytes)
        if status == 429 or status >= 500 or status in _TEMPORARY:
            raise ConnectorProviderUnavailableError("Smartsheet cannot send files now.")
        if status != 200:
            raise ConnectorContentError("The Smartsheet file cannot be read.")
        return body


def entries(answer: Mapping[str, Any], name: str) -> list[dict[str, Any]]:
    """The list of an answer; a missing list is an error, never an empty one."""
    found = answer.get(name)
    if not isinstance(found, list):
        raise ConnectorProviderUnavailableError("Smartsheet sent an answer without its list.")
    return [entry for entry in found if isinstance(entry, dict)]


def is_file_url(url: object) -> bool:
    try:
        target = httpx.URL(str(url or ""))
    except httpx.InvalidURL:
        return False
    return (
        target.scheme == "https"
        and target.port is None
        and not target.userinfo
        and _FILE_HOST.fullmatch(target.host) is not None
    )


def _raise(status: int, headers: httpx.Headers, answer: Mapping[str, Any]) -> None:
    code = answer.get("errorCode")
    if status == 429 or code == 4003:
        raise ConnectorRateLimitError(
            "The call limit of Smartsheet is reached.",
            retry_after_seconds=parse_retry_after(headers),
        )
    if status == 401 or code in _SIGN_IN_CODES:
        raise ConnectorAuthError("Smartsheet refused the sign-in. Connect again.")
    if code == 4008:
        raise ConnectorPermissionError(
            "The Smartsheet sign-in lacks a scope. Check the app and connect again."
        )
    if status >= 500 or status in _TEMPORARY or 300 <= status < 400 or code in _TEMPORARY_CODES:
        raise ConnectorProviderUnavailableError("Smartsheet is not available now.")
    if status == 404:
        raise SmartsheetNotFoundError("Smartsheet did not find the object.")
    if status == 403:
        raise SmartsheetNoAccessError("Smartsheet denied access to this account.")
    raise ConnectorPermissionError(f"Smartsheet did not accept the request (status {status}).")


@asynccontextmanager
async def smartsheet_client(
    credential: Mapping[str, Any], transport: httpx.AsyncBaseTransport | None = None
) -> AsyncIterator[SmartsheetClient]:
    token = str(credential.get("access_token") or "").strip()
    if not token:
        raise ConnectorAuthError("The Smartsheet sign-in is missing. Connect again.")
    region = region_of(credential)
    async with httpx.AsyncClient(
        timeout=TIMEOUT, transport=transport, follow_redirects=False
    ) as http:
        yield SmartsheetClient(http, token, region)
