"""Read-only HTTP calls to Guru.

Every request is a GET to ``https://api.getguru.com``. Of a ``Link`` header only the paging
token is used, and only when the link stays on that host; redirects are not followed.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from typing import Any

import httpx

from app.domains.connectors.providers.guru.config import Account
from app.domains.connectors.sdk.json_text import read_json
from app.domains.connectors.sdk.rate_limits import raise_for_rate_limit
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
)

HOST = "api.getguru.com"
BASE_URL = f"https://{HOST}"
API = "/api/v1"
TIMEOUT_SECONDS = 30.0
MAX_RESPONSE_BYTES = 20 * 1024 * 1024
MAX_LIST_PAGES = 200

Params = Mapping[str, str | int]


class GuruNotFoundError(ConnectorContentError):
    """The record does not exist (any more)."""


def _check(status: int, headers: httpx.Headers) -> None:
    raise_for_rate_limit(status, headers)
    if status == 401:
        raise ConnectorAuthError("Guru rejected the user token. Connect again with a new token.")
    if status == 403:
        raise ConnectorPermissionError("Guru denied access to this user token.")
    if status in (404, 410):
        raise GuruNotFoundError("The Guru record was not found.")
    if 400 <= status < 500 and status not in (408, 425):
        # About this one request: asking again gives the same answer.
        raise ConnectorContentError(f"Guru refused the request with status {status}")
    if status != 200:
        raise ConnectorProviderUnavailableError(f"Guru returned status {status}")


def _next_token(response: httpx.Response) -> str | None:
    link = response.links.get("next-page")
    if link is None:
        return None
    try:
        url = httpx.URL(str(link.get("url", "")).strip())
    except httpx.InvalidURL as exc:
        raise ConnectorProviderUnavailableError("Guru sent an unusable paging link.") from exc
    token = url.params.get("token")
    if url.scheme != "https" or url.host != HOST or not token:
        raise ConnectorProviderUnavailableError("Guru sent an unusable paging link.")
    return str(token)


class GuruClient:
    def __init__(self, http: httpx.AsyncClient) -> None:
        self._http = http

    async def get(
        self, path: str, params: Params | None = None, *, paged: bool = False
    ) -> tuple[Any, str | None]:
        """The answer of one request and, for a list, the token of the page after it."""
        body = bytearray()
        try:
            async with self._http.stream("GET", API + path, params=params) as response:
                _check(response.status_code, response.headers)
                following = _next_token(response) if paged else None
                async for chunk in response.aiter_bytes():
                    body.extend(chunk)
                    if len(body) > MAX_RESPONSE_BYTES:
                        raise ConnectorContentError("The Guru answer is too large.")
        except httpx.HTTPError as exc:
            raise ConnectorProviderUnavailableError("The Guru request failed.") from exc
        try:
            return read_json(body), following
        except ValueError as exc:
            raise ConnectorProviderUnavailableError("The Guru answer is not JSON.") from exc

    async def record(self, path: str) -> dict[str, Any]:
        data, _ = await self.get(path)
        if not isinstance(data, dict):
            raise ConnectorProviderUnavailableError("The Guru answer is not a record.")
        return data

    async def page(
        self, path: str, params: Params | None = None
    ) -> tuple[list[dict[str, Any]], str | None]:
        data, following = await self.get(path, params, paged=True)
        if not isinstance(data, list) or not all(isinstance(row, dict) for row in data):
            # Skipping a broken row would look like a removed item.
            raise ConnectorProviderUnavailableError("The Guru answer is not a list.")
        return data, following

    async def rows(self, path: str) -> list[dict[str, Any]]:
        """Every page of a list; never ends early without an error."""
        found: list[dict[str, Any]] = []
        token: str | None = None
        for _ in range(MAX_LIST_PAGES):
            rows, following = await self.page(path, {"token": token} if token else None)
            found += rows
            if following is None:
                return found
            if following == token:
                break
            token = following
        raise ConnectorProviderUnavailableError("The Guru list does not end.")


@asynccontextmanager
async def guru_client(
    account: Account, transport: httpx.AsyncBaseTransport | None = None
) -> AsyncIterator[GuruClient]:
    async with httpx.AsyncClient(
        base_url=BASE_URL,
        auth=httpx.BasicAuth(account.email, account.token),
        headers={"Accept": "application/json"},
        timeout=TIMEOUT_SECONDS,
        transport=transport,
        follow_redirects=False,
    ) as http:
        yield GuruClient(http)
