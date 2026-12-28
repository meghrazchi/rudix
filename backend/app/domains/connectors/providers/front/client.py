"""Read-only HTTP calls to the Front Core API.

Every request is a GET to ``https://api2.frontapp.com``. A next link of an answer is only
checked and its page token taken over: no address from an answer is ever requested, and
redirects are not followed, so the token cannot leave that host.
"""

from __future__ import annotations

import re
from collections.abc import AsyncIterator, Mapping, Sequence
from contextlib import asynccontextmanager
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx

from app.domains.connectors.sdk.json_text import read_json
from app.domains.connectors.sdk.rate_limits import raise_for_rate_limit
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
)

HOST = "api2.frontapp.com"
# Front also writes links with the address of the company.
_LINK_HOST = re.compile(r"api2\.frontapp\.com|[a-z0-9-]{1,63}\.api\.frontapp\.com", re.ASCII)
_ID = re.compile(r"[a-z]{3}_[A-Za-z0-9]{1,40}", re.ASCII)
TIMEOUT_SECONDS = 30.0
MAX_RESPONSE_BYTES = 10 * 1024 * 1024
MAX_LIST_PAGES = 100
PAGE_SIZE = 100

Params = Sequence[tuple[str, str]]


class FrontNotFoundError(ConnectorContentError):
    """The record does not exist (any more), or was merged into another one."""


def is_id(value: object, prefix: str) -> bool:
    return isinstance(value, str) and value.startswith(prefix) and bool(_ID.fullmatch(value))


def _check(status: int, headers: httpx.Headers) -> None:
    raise_for_rate_limit(status, headers)
    if status == 200:
        return
    if status == 401:
        raise ConnectorAuthError("Front rejected the sign-in. Connect again.")
    if status == 403:
        raise ConnectorPermissionError(
            "Front denied access. Check the permissions of the app and connect again."
        )
    if status in (301, 404):
        raise FrontNotFoundError("The Front record was not found.")
    raise ConnectorProviderUnavailableError(f"Front returned status {status}")


def _next_token(data: Mapping[str, Any], path: str, current: str | None) -> str | None:
    """The page token of the next page, None on the last one."""
    pagination = data.get("_pagination")
    link = pagination.get("next") if isinstance(pagination, Mapping) else None
    if link is None:
        return None
    parts = urlsplit(str(link))
    token = parse_qs(parts.query).get("page_token", [""])[0]
    if (
        parts.scheme != "https"
        or _LINK_HOST.fullmatch(parts.netloc) is None
        or parts.path != path
        or not token
        or token == current
    ):
        # Taken for the end, the rest of the list would look removed.
        raise ConnectorProviderUnavailableError("Front sent a next page link that cannot be used.")
    return token


class FrontClient:
    def __init__(self, http: httpx.AsyncClient) -> None:
        self._http = http
        # Sent so far; Front counts them per minute.
        self.requests = 0

    async def get(self, path: str, params: Params = ()) -> dict[str, Any]:
        body = bytearray()
        self.requests += 1
        try:
            async with self._http.stream("GET", path, params=list(params)) as response:
                _check(response.status_code, response.headers)
                async for chunk in response.aiter_bytes():
                    body.extend(chunk)
                    if len(body) > MAX_RESPONSE_BYTES:
                        raise ConnectorContentError("The Front answer is too large.")
        except httpx.HTTPError as exc:
            raise ConnectorProviderUnavailableError("The Front request failed.") from exc
        try:
            data = read_json(body)
        except ValueError as exc:
            raise ConnectorProviderUnavailableError("The Front answer is not JSON.") from exc
        if not isinstance(data, dict):
            raise ConnectorProviderUnavailableError("The Front answer is not a record.")
        return data

    async def page(
        self,
        path: str,
        prefix: str,
        token: str | None = None,
        *,
        limit: int | None = PAGE_SIZE,
        params: Params = (),
    ) -> tuple[list[dict[str, Any]], str | None]:
        """One page of a list whose entries have ids with ``prefix``, and the next token."""
        query = list(params)
        if limit is not None:
            query.append(("limit", str(max(1, min(limit, PAGE_SIZE)))))
        if token:
            query.append(("page_token", token))
        data = await self.get(path, query)
        rows = data.get("_results")
        if not isinstance(rows, list) or not all(
            isinstance(row, dict) and is_id(row.get("id"), prefix) for row in rows
        ):
            # Skipping a broken row would look like a removed item.
            raise ConnectorProviderUnavailableError("The Front answer is not the expected list.")
        return rows, _next_token(data, path, token)

    async def every(
        self, path: str, prefix: str, *, limit: int | None = PAGE_SIZE, params: Params = ()
    ) -> list[dict[str, Any]]:
        """All pages of a list; never ends early without an error."""
        found: list[dict[str, Any]] = []
        token: str | None = None
        for _ in range(MAX_LIST_PAGES):
            rows, token = await self.page(path, prefix, token, limit=limit, params=params)
            found.extend(rows)
            if token is None:
                return found
        raise ConnectorProviderUnavailableError("The Front list has too many pages.")


@asynccontextmanager
async def front_client(
    credential: Mapping[str, Any], transport: httpx.AsyncBaseTransport | None = None
) -> AsyncIterator[FrontClient]:
    token = str(credential.get("access_token") or "").strip()
    if not token:
        raise ConnectorAuthError("Front credential has no access token.")
    async with httpx.AsyncClient(
        base_url=f"https://{HOST}",
        headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
        timeout=TIMEOUT_SECONDS,
        transport=transport,
        follow_redirects=False,
    ) as http:
        yield FrontClient(http)
