"""Read-only HTTP calls to one Freshservice account.

Every request is a GET to ``https://<subdomain>.freshservice.com``. The ``link`` header only
says whether there is another page; its address is never followed, and neither are redirects,
so the key cannot leave that host.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from typing import Any

import httpx

from app.core.egress_guard import check_url_syntax
from app.domains.connectors.providers.freshservice.config import Account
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
PAGE_SIZE = 100

Params = Mapping[str, str | int]


class FreshserviceNotFoundError(ConnectorContentError):
    """The record does not exist (any more)."""


class FreshserviceFolderDeniedError(ConnectorContentError):
    """The agent of the key cannot see this one solution folder."""


class FreshserviceTooLargeError(ConnectorContentError):
    """The answer is larger than one call may bring."""

    def __init__(self, *, more: bool) -> None:
        super().__init__("The Freshservice answer is too large.")
        # Whether another page follows; the header came before the body.
        self.more = more


class FreshserviceFeatureError(ConnectorPermissionError):
    """The account does not have the feature behind this address."""


def _error_code(body: bytes) -> str:
    try:
        data = read_json(body)
    except ValueError:
        return ""
    if not isinstance(data, dict):
        return ""
    errors = data.get("errors")
    first = errors[0] if isinstance(errors, list) and errors else data
    return str(first.get("code") or "") if isinstance(first, dict) else ""


def _check(status: int, headers: httpx.Headers, body: bytes) -> None:
    raise_for_rate_limit(status, headers)
    if status == 200:
        return
    if status == 401:
        raise ConnectorAuthError("Freshservice rejected the API key. Connect again with a new key.")
    if status == 403:
        code = _error_code(body)
        if code == "folder_access_denied":
            raise FreshserviceFolderDeniedError("Freshservice denied access to a solution folder.")
        if code == "require_feature":
            raise FreshserviceFeatureError("This Freshservice account lacks a needed feature.")
        raise ConnectorPermissionError("Freshservice denied access to this API key.")
    if status == 404:
        raise FreshserviceNotFoundError("The Freshservice record was not found.")
    raise ConnectorProviderUnavailableError(f"Freshservice returned status {status}")


class FreshserviceClient:
    def __init__(self, http: httpx.AsyncClient) -> None:
        self._http = http

    async def _get(self, path: str, params: Params | None) -> tuple[dict[str, Any], bool]:
        body = bytearray()
        try:
            async with self._http.stream("GET", path, params=params) as response:
                more = "next" in response.links
                async for chunk in response.aiter_bytes():
                    body.extend(chunk)
                    if len(body) > MAX_RESPONSE_BYTES:
                        raise FreshserviceTooLargeError(more=more)
                _check(response.status_code, response.headers, bytes(body))
        except httpx.HTTPError as exc:
            raise ConnectorProviderUnavailableError("The Freshservice request failed.") from exc
        try:
            data = read_json(body)
        except ValueError as exc:
            raise ConnectorProviderUnavailableError("The Freshservice answer is not JSON.") from exc
        if not isinstance(data, dict):
            raise ConnectorProviderUnavailableError("The Freshservice answer is not an object.")
        return data, more

    async def record(self, path: str, key: str) -> dict[str, Any]:
        data, _ = await self._get(path, None)
        record = data.get(key)
        if not isinstance(record, dict):
            raise ConnectorProviderUnavailableError("The Freshservice answer is not a record.")
        return record

    async def page(
        self,
        path: str,
        key: str,
        page: int,
        size: int = PAGE_SIZE,
        params: Params | None = None,
    ) -> tuple[list[dict[str, Any]], bool]:
        """One page of a list, and whether another one follows."""
        query = {**(params or {}), "page": page, "per_page": max(1, min(size, PAGE_SIZE))}
        data, more = await self._get(path, query)
        return _rows(data, key), more

    async def whole(self, path: str, key: str) -> list[dict[str, Any]]:
        """A list that is documented without paging; a second page is an error."""
        data, more = await self._get(path, None)
        if more:
            raise ConnectorProviderUnavailableError("A Freshservice list is unexpectedly long.")
        return _rows(data, key)


def _rows(data: dict[str, Any], key: str) -> list[dict[str, Any]]:
    rows = data.get(key)
    if not isinstance(rows, list) or not all(
        isinstance(row, dict) and type(row.get("id")) is int for row in rows
    ):
        # Skipping a broken row would look like a removed item.
        raise ConnectorProviderUnavailableError("The Freshservice answer is not a list.")
    return rows


@asynccontextmanager
async def freshservice_client(
    account: Account, transport: httpx.AsyncBaseTransport | None = None
) -> AsyncIterator[FreshserviceClient]:
    # The shared syntax check of customer-given addresses. The host is one label in front of a
    # fixed domain, so there is no other address it could lead to.
    base_url = check_url_syntax(account.base_url, target="webhook", require_https=True)
    async with httpx.AsyncClient(
        base_url=base_url,
        # Freshservice takes the key as the user name of Basic authentication.
        auth=httpx.BasicAuth(account.api_key, "X"),
        headers={"Accept": "application/json"},
        timeout=TIMEOUT_SECONDS,
        transport=transport,
        follow_redirects=False,
    ) as http:
        yield FreshserviceClient(http)
