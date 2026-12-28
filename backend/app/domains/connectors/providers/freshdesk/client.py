"""Read-only HTTP calls to one Freshdesk account.

Every request is a GET to ``https://<subdomain>.freshdesk.com``. The ``link`` header only says
whether there is another page; its address is never followed, and neither are redirects, so
the key cannot leave that host.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from typing import Any

import httpx

from app.core.egress_guard import check_url_syntax
from app.domains.connectors.providers.freshdesk.config import Account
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
MAX_LIST_PAGES = 100
PAGE_SIZE = 100

Params = Mapping[str, str | int]


class FreshdeskNotFoundError(ConnectorContentError):
    """The record does not exist (any more)."""


def _check(status: int, headers: httpx.Headers) -> None:
    raise_for_rate_limit(status, headers)
    if status == 401:
        raise ConnectorAuthError("Freshdesk rejected the API key. Connect again with a new key.")
    if status == 403:
        raise ConnectorPermissionError("Freshdesk denied access to this API key.")
    if status == 404:
        raise FreshdeskNotFoundError("The Freshdesk record was not found.")
    if status != 200:
        raise ConnectorProviderUnavailableError(f"Freshdesk returned status {status}")


class FreshdeskClient:
    def __init__(self, http: httpx.AsyncClient) -> None:
        self._http = http

    async def _get(self, path: str, params: Params | None) -> tuple[Any, bool]:
        body = bytearray()
        try:
            async with self._http.stream("GET", path, params=params) as response:
                _check(response.status_code, response.headers)
                more = "next" in response.links
                async for chunk in response.aiter_bytes():
                    body.extend(chunk)
                    if len(body) > MAX_RESPONSE_BYTES:
                        raise ConnectorContentError("The Freshdesk answer is too large.")
        except httpx.HTTPError as exc:
            raise ConnectorProviderUnavailableError("The Freshdesk request failed.") from exc
        try:
            return read_json(body), more
        except ValueError as exc:
            raise ConnectorProviderUnavailableError("The Freshdesk answer is not JSON.") from exc

    async def record(self, path: str) -> dict[str, Any]:
        data, _ = await self._get(path, None)
        if not isinstance(data, dict):
            raise ConnectorProviderUnavailableError("The Freshdesk answer is not a record.")
        return data

    async def page(
        self, path: str, page: int, size: int, params: Params | None = None
    ) -> tuple[list[dict[str, Any]], bool]:
        """One page of a list, and whether another one follows."""
        query = {**(params or {}), "page": page, "per_page": max(1, min(size, PAGE_SIZE))}
        data, more = await self._get(path, query)
        if not isinstance(data, list) or not all(
            isinstance(row, dict) and isinstance(row.get("id"), int) for row in data
        ):
            # Skipping a broken row would look like a removed item.
            raise ConnectorProviderUnavailableError("The Freshdesk answer is not a list.")
        return data, more

    async def pages(self, path: str) -> AsyncIterator[list[dict[str, Any]]]:
        """Every page of a list; never ends early without an error."""
        for number in range(1, MAX_LIST_PAGES + 1):
            rows, more = await self.page(path, number, PAGE_SIZE)
            yield rows
            if not more:
                return
        raise ConnectorProviderUnavailableError("The Freshdesk list has too many pages.")


@asynccontextmanager
async def freshdesk_client(
    account: Account, transport: httpx.AsyncBaseTransport | None = None
) -> AsyncIterator[FreshdeskClient]:
    # The shared syntax check of customer-given addresses. The host is one label in front of a
    # fixed domain, so there is no other address it could lead to.
    base_url = check_url_syntax(account.base_url, target="webhook", require_https=True)
    async with httpx.AsyncClient(
        base_url=base_url,
        # Freshdesk takes the key as the user name of Basic authentication.
        auth=httpx.BasicAuth(account.api_key, "X"),
        headers={"Accept": "application/json"},
        timeout=TIMEOUT_SECONDS,
        transport=transport,
        follow_redirects=False,
    ) as http:
        yield FreshdeskClient(http)
