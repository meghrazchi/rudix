"""Read-only GraphQL calls to Linear.

GraphQL uses POST for reading too. The client accepts only the fixed queries of ``queries.py``,
so it has no way to send a mutation. There is one address, and redirects are not followed, so
the token cannot leave that host.
"""

from __future__ import annotations

import time
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from typing import Any

import httpx

from app.domains.connectors.providers.linear.queries import Query
from app.domains.connectors.sdk.json_text import read_json
from app.domains.connectors.sdk.rate_limits import parse_retry_after
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
    ConnectorRateLimitError,
)

API_URL = "https://api.linear.app/graphql"
TIMEOUT_SECONDS = 30.0
MAX_RESPONSE_BYTES = 40 * 1024 * 1024
MAX_WAIT_SECONDS = 3600

_AUTH = frozenset({"AUTHENTICATION_ERROR", "UNAUTHENTICATED"})
_FORBIDDEN = frozenset({"FORBIDDEN", "FEATURE_NOT_ACCESSIBLE"})
_REJECTED = frozenset(
    {"INVALID_INPUT", "BAD_USER_INPUT", "USER_ERROR", "GRAPHQL_VALIDATION_FAILED"}
)

Node = dict[str, Any]


def _wait_seconds(headers: httpx.Headers) -> int:
    """``Retry-After``, or the reset time of a used-up quota (UTC epoch milliseconds)."""
    if headers.get("retry-after"):
        return parse_retry_after(headers)
    waits = [60]
    for quota in ("requests", "complexity", "endpoint-requests"):
        reset = headers.get(f"x-ratelimit-{quota}-reset", "")
        if headers.get(f"x-ratelimit-{quota}-remaining") == "0" and reset.isdecimal():
            waits.append(int(reset) // 1000 - int(time.time()) + 1)
    return min(max(waits), MAX_WAIT_SECONDS)


def _error_codes(body: object) -> set[str] | None:
    """The codes of a GraphQL error list, None when there is none."""
    errors = body.get("errors") if isinstance(body, dict) else None
    if not errors:
        return None
    codes: set[str] = set()
    for error in errors if isinstance(errors, list) else []:
        extensions = error.get("extensions") if isinstance(error, dict) else None
        if isinstance(extensions, dict):
            values = (extensions.get("code"), extensions.get("type"))
            codes.update(str(v).upper().replace(" ", "_") for v in values if v)
    return codes


def _check(status: int, headers: httpx.Headers, body: object) -> None:
    """Raise unless the answer is complete. Partial data with errors is never used."""
    codes = _error_codes(body)
    known = codes or set()
    if status == 429 or "RATELIMITED" in known:
        raise ConnectorRateLimitError(
            "Linear asks to wait before more requests",
            retry_after_seconds=_wait_seconds(headers),
        )
    if status == 401 or known & _AUTH:
        raise ConnectorAuthError("Linear rejected the token")
    if status == 403 or known & _FORBIDDEN:
        raise ConnectorPermissionError("Linear denied access")
    if known & _REJECTED or (400 <= status < 500 and status not in (408, 425)):
        raise ConnectorContentError("Linear rejected a request of the connector")
    if status != 200 or codes is not None:
        raise ConnectorProviderUnavailableError(f"Linear could not answer (status {status})")


def page_of(connection: object, previous: str | None = None) -> tuple[list[Node], str | None]:
    """The entries of one page and the cursor of the next. Never ends silently."""
    nodes = connection.get("nodes") if isinstance(connection, dict) else None
    info = connection.get("pageInfo") if isinstance(connection, dict) else None
    if (
        not isinstance(nodes, list)
        or not all(isinstance(node, dict) and node.get("id") for node in nodes)
        or not isinstance(info, dict)
        or not isinstance(info.get("hasNextPage"), bool)
    ):
        raise ConnectorProviderUnavailableError("Linear sent an incomplete page")
    if not info["hasNextPage"]:
        return nodes, None
    after = info.get("endCursor")
    if not isinstance(after, str) or not after or after == previous:
        raise ConnectorProviderUnavailableError("Linear paging cursor is missing or repeats")
    return nodes, after


class LinearClient:
    def __init__(self, http: httpx.AsyncClient) -> None:
        self._http = http

    async def run(self, query: Query, variables: Mapping[str, Any]) -> dict[str, Any]:
        content = bytearray()
        payload = {"query": query.value, "variables": dict(variables)}
        try:
            async with self._http.stream("POST", API_URL, json=payload) as response:
                async for chunk in response.aiter_bytes():
                    content.extend(chunk)
                    if len(content) > MAX_RESPONSE_BYTES:
                        raise ConnectorContentError("Linear answer is too large")
        except httpx.HTTPError as exc:
            raise ConnectorProviderUnavailableError("Linear request failed") from exc
        try:
            body = read_json(content)
        except ValueError:
            body = None
        _check(response.status_code, response.headers, body)
        data = body.get("data") if isinstance(body, dict) else None
        if not isinstance(data, dict):
            raise ConnectorProviderUnavailableError("Linear answer has no data")
        return data

    async def page(
        self, query: Query, root: str, variables: Mapping[str, Any]
    ) -> tuple[list[Node], str | None]:
        data = await self.run(query, variables)
        return page_of(data.get(root), variables.get("after"))


@asynccontextmanager
async def linear_client(
    credential: Mapping[str, Any], transport: httpx.AsyncBaseTransport | None = None
) -> AsyncIterator[LinearClient]:
    token = str(credential.get("access_token") or "").strip()
    if not token:
        raise ConnectorAuthError("Linear credential has no access token")
    async with httpx.AsyncClient(
        headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
        timeout=TIMEOUT_SECONDS,
        transport=transport,
        follow_redirects=False,
    ) as http:
        yield LinearClient(http)
