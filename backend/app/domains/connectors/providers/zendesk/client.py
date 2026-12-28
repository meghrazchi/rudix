"""Read-only HTTP calls to one Zendesk account.

Every request goes to ``https://<subdomain>.zendesk.com``. Paging uses the cursor value of
the answer, never a link from it, and redirects are not followed, so the token cannot leave
that host.
"""

from __future__ import annotations

import re
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from typing import Any

import httpx

from app.domains.connectors.providers.zendesk.registration import SUBDOMAIN_PATTERN
from app.domains.connectors.sdk.json_text import read_json
from app.domains.connectors.sdk.rate_limits import raise_for_rate_limit
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
)

TIMEOUT_SECONDS = 30.0
MAX_RESPONSE_BYTES = 20 * 1024 * 1024
MAX_LIST_PAGES = 200

Params = Mapping[str, str | int | list[str]]


class ZendeskNotFoundError(ConnectorContentError):
    """The record does not exist (any more)."""


class ZendeskBadRequestError(ConnectorContentError):
    """Zendesk rejected the request; on a continuation usually an expired cursor."""


def next_after(data: dict[str, Any], previous: str | None) -> str | None:
    """The cursor of the next page, None on the last one. Never ends silently."""
    meta = data.get("meta")
    if not isinstance(meta, dict) or not isinstance(meta.get("has_more"), bool):
        raise ConnectorProviderUnavailableError("Zendesk page has no paging information")
    if not meta["has_more"]:
        return None
    after = meta.get("after_cursor")
    if not isinstance(after, str) or not after or after == previous:
        raise ConnectorProviderUnavailableError("Zendesk paging cursor is missing or repeats")
    return after


def records(data: dict[str, Any], key: str) -> list[dict[str, Any]]:
    value = data.get(key)
    if not isinstance(value, list):
        raise ConnectorProviderUnavailableError(f"Zendesk answer has no '{key}' list")
    return [entry for entry in value if isinstance(entry, dict)]


def _check(status: int, headers: httpx.Headers) -> None:
    raise_for_rate_limit(status, headers)
    if status == 401:
        raise ConnectorAuthError("Zendesk rejected the token")
    if status == 403:
        raise ConnectorPermissionError("Zendesk denied access")
    if status == 404:
        raise ZendeskNotFoundError("Zendesk record not found")
    if status in (400, 422):
        raise ZendeskBadRequestError(f"Zendesk rejected the request ({status})")
    if status != 200:
        raise ConnectorProviderUnavailableError(f"Zendesk returned status {status}")


class ZendeskClient:
    def __init__(self, http: httpx.AsyncClient) -> None:
        self._http = http

    async def get(self, path: str, params: Params | None = None) -> dict[str, Any]:
        body = bytearray()
        try:
            async with self._http.stream("GET", path, params=params) as response:
                _check(response.status_code, response.headers)
                async for chunk in response.aiter_bytes():
                    body.extend(chunk)
                    if len(body) > MAX_RESPONSE_BYTES:
                        raise ConnectorContentError("Zendesk answer is too large")
        except httpx.HTTPError as exc:
            raise ConnectorProviderUnavailableError("Zendesk request failed") from exc
        try:
            data = read_json(body)
        except ValueError as exc:
            raise ConnectorProviderUnavailableError("Zendesk answer is not JSON") from exc
        if not isinstance(data, dict):
            raise ConnectorProviderUnavailableError("Zendesk answer is not an object")
        return data

    async def pages(self, path: str, params: Params | None = None) -> AsyncIterator[dict[str, Any]]:
        """Every page of a cursor-paged list."""
        query: dict[str, str | int | list[str]] = {**(params or {}), "page[size]": 100}
        after: str | None = None
        for _ in range(MAX_LIST_PAGES):
            data = await self.get(path, query)
            yield data
            after = next_after(data, after)
            if after is None:
                return
            query["page[after]"] = after
        raise ConnectorProviderUnavailableError("Zendesk list has too many pages")


@asynccontextmanager
async def zendesk_client(
    credential: Mapping[str, Any], transport: httpx.AsyncBaseTransport | None = None
) -> AsyncIterator[ZendeskClient]:
    token = str(credential.get("access_token") or "").strip()
    if not token:
        raise ConnectorAuthError("Zendesk credential has no access token")
    subdomain = str(credential.get("subdomain") or "")
    if re.fullmatch(SUBDOMAIN_PATTERN, subdomain) is None:
        raise ConnectorPermissionError("Zendesk subdomain is missing or not valid")
    async with httpx.AsyncClient(
        base_url=f"https://{subdomain}.zendesk.com",
        headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
        timeout=TIMEOUT_SECONDS,
        transport=transport,
        follow_redirects=False,
    ) as http:
        yield ZendeskClient(http)
