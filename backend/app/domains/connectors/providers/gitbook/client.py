"""Read-only HTTP calls to GitBook.

Every request is a GET to ``https://api.gitbook.com`` with the token in the ``Authorization``
header. Paging uses only the ``next.page`` value, never an address; redirects are not followed.
"""

from __future__ import annotations

import time
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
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

BASE_URL = "https://api.gitbook.com"
API = "/v1"
TIMEOUT_SECONDS = 30.0
MAX_RESPONSE_BYTES = 20 * 1024 * 1024
MAX_LIST_PAGES = 100
# The documented window is one hour.
MAX_WAIT_SECONDS = 3600

Params = Mapping[str, str | int]


class GitBookNotFoundError(ConnectorContentError):
    """The record does not exist, or this token may not know that it does."""


class GitBookDeniedError(ConnectorPermissionError):
    """The token may not read this record."""


def _wait_seconds(headers: httpx.Headers) -> int:
    reset = headers.get("x-ratelimit-reset", "")
    if headers.get("retry-after") or not reset.isdecimal():
        return parse_retry_after(headers)
    return max(1, min(int(reset) - int(time.time()), MAX_WAIT_SECONDS))


def _check(status: int, headers: httpx.Headers) -> None:
    if status == 429:
        raise ConnectorRateLimitError(
            "GitBook asks to wait before the next request.",
            retry_after_seconds=_wait_seconds(headers),
        )
    if status == 401:
        raise ConnectorAuthError("GitBook rejected the API token. Connect again with a new token.")
    if status == 403:
        raise GitBookDeniedError("GitBook denied access to this API token.")
    if status in (404, 410):
        raise GitBookNotFoundError("The GitBook record was not found.")
    if 400 <= status < 500 and status not in (408, 425):
        # About this one request: asking again gives the same answer.
        raise ConnectorContentError(f"GitBook refused the request with status {status}")
    if status != 200:
        raise ConnectorProviderUnavailableError(f"GitBook returned status {status}")


class GitBookClient:
    def __init__(self, http: httpx.AsyncClient) -> None:
        self._http = http
        self.requests = 0

    async def record(self, path: str, params: Params | None = None) -> dict[str, Any]:
        self.requests += 1
        body = bytearray()
        try:
            async with self._http.stream("GET", API + path, params=params) as response:
                _check(response.status_code, response.headers)
                async for chunk in response.aiter_bytes():
                    body.extend(chunk)
                    if len(body) > MAX_RESPONSE_BYTES:
                        raise ConnectorContentError("The GitBook answer is too large.")
        except httpx.HTTPError as exc:
            raise ConnectorProviderUnavailableError("The GitBook request failed.") from exc
        try:
            data = read_json(body)
        except NestedTooDeeplyError as exc:
            raise ConnectorContentError("The GitBook answer is nested too deeply.") from exc
        except ValueError as exc:
            raise ConnectorProviderUnavailableError("The GitBook answer is not JSON.") from exc
        if not isinstance(data, dict):
            raise ConnectorProviderUnavailableError("The GitBook answer is not a record.")
        return data

    async def rows(self, path: str) -> list[dict[str, Any]]:
        """Every page of a list; never ends early without an error."""
        found: list[dict[str, Any]] = []
        token = ""
        seen: set[str] = set()
        for _ in range(MAX_LIST_PAGES):
            params: dict[str, str | int] = {"limit": 1000}
            if token:
                params["page"] = token
            data = await self.record(path, params)
            items = data.get("items")
            if not isinstance(items, list) or not all(isinstance(row, dict) for row in items):
                # Skipping a broken row would look like a removed item.
                raise ConnectorProviderUnavailableError("The GitBook answer is not a list.")
            found += items
            following = data.get("next")
            if following is None:
                return found
            value = following.get("page") if isinstance(following, dict) else None
            if not isinstance(value, str) or not value or value in seen:
                break
            seen.add(value)
            token = value
        raise ConnectorProviderUnavailableError("The GitBook list does not end.")


@asynccontextmanager
async def gitbook_client(
    token: str, transport: httpx.AsyncBaseTransport | None = None
) -> AsyncIterator[GitBookClient]:
    async with httpx.AsyncClient(
        base_url=BASE_URL,
        headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
        timeout=TIMEOUT_SECONDS,
        transport=transport,
        follow_redirects=False,
    ) as http:
        yield GitBookClient(http)
