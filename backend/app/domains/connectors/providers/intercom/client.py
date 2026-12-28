"""Read-only HTTP calls to one Intercom workspace.

Every request goes to the API host of the chosen region, one of three fixed ones. Paging uses
page numbers and cursors, never a link from an answer, and redirects are not followed, so the
token cannot leave that host. The only POST is the conversation search.
"""

from __future__ import annotations

import math
import time
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from typing import Any

import httpx

from app.domains.connectors.providers.intercom.config import parse_settings
from app.domains.connectors.providers.intercom.registration import REGIONS
from app.domains.connectors.sdk.json_text import read_json
from app.domains.connectors.sdk.rate_limits import parse_retry_after
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
    ConnectorRateLimitError,
)

API_VERSION = "2.19"
TIMEOUT_SECONDS = 30.0
MAX_RESPONSE_BYTES = 20 * 1024 * 1024
# Limits are given out in windows of ten seconds.
DEFAULT_WAIT_SECONDS = 10
MAX_WAIT_SECONDS = 3600

Params = Mapping[str, str | int]


class IntercomNotFoundError(ConnectorContentError):
    """The record does not exist (any more)."""


class IntercomBadRequestError(ConnectorContentError):
    """Intercom rejected the request; on a continuation usually an old cursor."""


class IntercomForbiddenError(ConnectorPermissionError):
    """The connected teammate may not read this."""


def records(data: Mapping[str, Any], key: str) -> list[dict[str, Any]]:
    value = data.get(key)
    if not isinstance(value, list):
        raise ConnectorProviderUnavailableError(f"Intercom answer has no '{key}' list")
    return [entry for entry in value if isinstance(entry, dict)]


def total_pages(data: Mapping[str, Any], page: int) -> int:
    """How many pages a numbered list has. Some lists send no ``next``, so the numbers decide.

    Intercom returns them as strings when the request names them.
    """
    pages = data.get("pages")
    try:
        here, total = int(pages["page"]), int(pages["total_pages"])  # type: ignore[index]
    except (KeyError, TypeError, ValueError):
        raise ConnectorProviderUnavailableError("Intercom page has no paging information") from None
    if here != page:
        raise ConnectorProviderUnavailableError("Intercom returned another page than asked for")
    return total


def next_cursor(data: Mapping[str, Any], previous: str | None) -> str | None:
    """The cursor of the next page of a search, None on the last one."""
    pages = data.get("pages")
    if not isinstance(pages, dict):
        raise ConnectorProviderUnavailableError("Intercom page has no paging information")
    following = pages.get("next")
    if following is None:
        return None
    after = following.get("starting_after") if isinstance(following, dict) else None
    if not isinstance(after, str) or not after or after == previous:
        raise ConnectorProviderUnavailableError("Intercom paging cursor is missing or repeats")
    return after


def _wait_seconds(headers: httpx.Headers) -> int:
    if "retry-after" in headers:
        return parse_retry_after(headers, default_seconds=DEFAULT_WAIT_SECONDS)
    try:
        wait = math.ceil(int(headers.get("x-ratelimit-reset", "")) - time.time())
    except ValueError:
        return DEFAULT_WAIT_SECONDS
    return max(1, min(wait, MAX_WAIT_SECONDS))


def _error_code(body: bytes | bytearray) -> str:
    try:
        return str(read_json(body)["errors"][0]["code"])
    except (ValueError, KeyError, IndexError, TypeError):
        return ""


def _check(status: int, headers: httpx.Headers, body: bytes | bytearray) -> None:
    if status == 200:
        return
    if status == 429:
        raise ConnectorRateLimitError(
            "Intercom asks to wait", retry_after_seconds=_wait_seconds(headers)
        )
    if status == 401 and _error_code(body) == "token_unauthorized":
        raise ConnectorPermissionError(
            "The Intercom app lacks a permission. Add it in the Developer Hub and connect again"
        )
    if status == 401:
        raise ConnectorAuthError("Intercom rejected the token")
    if status == 403:
        raise IntercomForbiddenError("Intercom denied access")
    if status == 404:
        raise IntercomNotFoundError("Intercom record not found")
    if status in (400, 422):
        raise IntercomBadRequestError(f"Intercom rejected the request ({status})")
    raise ConnectorProviderUnavailableError(f"Intercom returned status {status}")


class IntercomClient:
    def __init__(self, http: httpx.AsyncClient) -> None:
        self._http = http

    async def get(self, path: str, params: Params | None = None) -> dict[str, Any]:
        return await self._read("GET", path, params=params)

    async def search_conversations(self, query: Mapping[str, Any]) -> dict[str, Any]:
        return await self._read("POST", "/conversations/search", body=query)

    async def _read(
        self,
        method: str,
        path: str,
        *,
        params: Params | None = None,
        body: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        content = bytearray()
        try:
            async with self._http.stream(method, path, params=params, json=body) as response:
                async for chunk in response.aiter_bytes():
                    content.extend(chunk)
                    if len(content) > MAX_RESPONSE_BYTES:
                        raise ConnectorContentError("Intercom answer is too large")
                _check(response.status_code, response.headers, content)
        except httpx.HTTPError as exc:
            raise ConnectorProviderUnavailableError("Intercom request failed") from exc
        try:
            data = read_json(content)
        except ValueError as exc:
            raise ConnectorProviderUnavailableError("Intercom answer is not JSON") from exc
        if not isinstance(data, dict):
            raise ConnectorProviderUnavailableError("Intercom answer is not an object")
        return data


@asynccontextmanager
async def intercom_client(
    credential: Mapping[str, Any], transport: httpx.AsyncBaseTransport | None = None
) -> AsyncIterator[IntercomClient]:
    token = str(credential.get("access_token") or "").strip()
    if not token:
        raise ConnectorAuthError("Intercom credential has no access token")
    host = REGIONS[parse_settings(credential).address][0]
    async with httpx.AsyncClient(
        base_url=f"https://{host}",
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/json",
            "Intercom-Version": API_VERSION,
        },
        timeout=TIMEOUT_SECONDS,
        transport=transport,
        follow_redirects=False,
    ) as http:
        yield IntercomClient(http)
