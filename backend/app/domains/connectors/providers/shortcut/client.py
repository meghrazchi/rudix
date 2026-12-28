"""Calls to the Shortcut REST API v4: one fixed host, GET only, error mapping, size limits.

The token goes to ``api.app.shortcut.com`` only. Redirects are not followed, and of a
``next_page_url`` only its cursor is used.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from typing import Any
from urllib.parse import parse_qs, urlsplit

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

API_URL = "https://api.app.shortcut.com/api/v4"
TIMEOUT_SECONDS = 60.0
MAX_ANSWER_BYTES = 30 * 1024 * 1024
PAGE_SIZE = 100
# Of one list that is read in one go: comments of an item, or the members.
MAX_LIST_PAGES = 100


class ShortcutRefusedError(ConnectorContentError):
    """Shortcut did not accept the request."""


class ShortcutMissingError(ShortcutRefusedError):
    """HTTP 404 or 410: gone, or the token cannot see it."""


class ShortcutTooLargeError(ShortcutRefusedError):
    """The answer is there, but larger than Rudix reads at once."""


class ShortcutDeniedError(ConnectorPermissionError):
    """HTTP 403: the token may not read this one thing."""


class ShortcutClient:
    def __init__(self, http: httpx.AsyncClient, token: str) -> None:
        self._http = http
        self._token = token

    async def get(self, path: str, query: Mapping[str, str] | None = None) -> dict[str, Any]:
        headers = {"Authorization": f"Bearer {self._token}", "Accept": "application/json"}
        body = bytearray()
        try:
            async with self._http.stream(
                "GET", f"{API_URL}/{path}", headers=headers, params=dict(query or {})
            ) as response:
                _check(response)
                async for chunk in response.aiter_bytes():
                    body.extend(chunk)
                    if len(body) > MAX_ANSWER_BYTES:
                        raise ShortcutTooLargeError("The answer of Shortcut is too large.")
        except httpx.HTTPError as exc:
            raise ConnectorProviderUnavailableError("Shortcut could not be reached.") from exc
        try:
            answer = read_json(body)
        except ValueError:
            answer = None
        if not isinstance(answer, dict):
            raise ConnectorProviderUnavailableError("Shortcut sent an unreadable answer.")
        return answer

    async def entity(self, path: str, query: Mapping[str, str] | None = None) -> dict[str, Any]:
        found = (await self.get(path, query)).get("entity")
        if not isinstance(found, dict):
            raise ConnectorProviderUnavailableError("Shortcut left out the record.")
        return found

    async def page(
        self, path: str, query: Mapping[str, str], cursor: str | None
    ) -> tuple[list[dict[str, Any]], str | None]:
        """One page of a list. With a cursor no other parameter may be sent."""
        answer = await self.get(path, {"cursor": cursor} if cursor else query)
        rows = answer.get("entities")
        if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
            raise ConnectorProviderUnavailableError("Shortcut left out a list.")
        following = _cursor_of(answer.get("next_page_url"))
        if following is not None and following == cursor:
            raise ConnectorProviderUnavailableError("Shortcut repeated a page.")
        return rows, following

    async def every(
        self, path: str, query: Mapping[str, str] | None = None
    ) -> list[dict[str, Any]]:
        """A whole list, never a part of one."""
        found: list[dict[str, Any]] = []
        cursor: str | None = None
        seen: set[str] = set()
        query = {**(query or {}), "limit": str(PAGE_SIZE)}
        for _ in range(MAX_LIST_PAGES):
            rows, cursor = await self.page(path, query, cursor)
            found += rows
            if cursor is None:
                return found
            if cursor in seen:
                raise ConnectorProviderUnavailableError("Shortcut repeated a page.")
            seen.add(cursor)
        raise ShortcutTooLargeError("A Shortcut list is longer than Rudix reads.")


def _cursor_of(url: object) -> str | None:
    if url is None or url == "":
        return None
    values: list[str] = []
    if isinstance(url, str):
        try:
            values = parse_qs(urlsplit(url).query).get("cursor", [])
        except ValueError:
            values = []
    if len(values) != 1:
        raise ConnectorProviderUnavailableError("Shortcut named a next page without a cursor.")
    return values[0]


def _check(response: httpx.Response) -> None:
    status = response.status_code
    if status == 200:
        return
    if status == 429:
        raise ConnectorRateLimitError(
            "The call limit of Shortcut is reached.",
            retry_after_seconds=parse_retry_after(response.headers),
        )
    if status == 401:
        raise ConnectorAuthError("Shortcut refused the API token. Connect again.")
    if status == 403:
        raise ShortcutDeniedError("Shortcut denied access. Check the API token and its member.")
    if status in (404, 410):
        raise ShortcutMissingError("Shortcut does not have this any more.")
    if status >= 500 or status in (408, 425) or status < 400:
        raise ConnectorProviderUnavailableError("Shortcut is not available now.")
    raise ShortcutRefusedError("Shortcut did not accept the request.")


@asynccontextmanager
async def shortcut_client(
    credential: Mapping[str, Any], transport: httpx.AsyncBaseTransport | None = None
) -> AsyncIterator[ShortcutClient]:
    token = str(credential.get("api_token") or credential.get("access_token") or "").strip()
    if not token:
        raise ConnectorAuthError("The Shortcut API token is missing. Connect again.")
    async with httpx.AsyncClient(
        timeout=TIMEOUT_SECONDS, transport=transport, follow_redirects=False
    ) as http:
        yield ShortcutClient(http, token)
