"""Calls to the Productboard REST API v2: one fixed host, reads only, error mapping.

The token goes to this host only and redirects are not followed. A next link is used for its
``pageCursor`` alone, so no answer can send the token elsewhere. Decimal numbers are read as
text, so that they keep all their digits.
"""

from __future__ import annotations

import re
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
    ConnectorProviderUnavailableError,
    ConnectorRateLimitError,
)

API_URL = "https://api.productboard.com/v2"
TIMEOUT_SECONDS = 60.0
MAX_ANSWER_BYTES = 50 * 1024 * 1024
_ID = re.compile(r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}")


class ProductboardRefusedError(ConnectorContentError):
    """Productboard did not accept this request; other requests may still work."""


class ProductboardMissingError(ProductboardRefusedError):
    """Deleted, merged into another item, or not open to this sign-in."""


class ProductboardDeniedError(ProductboardRefusedError):
    """HTTP 403: the role or the scopes of the sign-in do not allow this."""


def is_id(value: Any) -> bool:
    return isinstance(value, str) and _ID.fullmatch(value) is not None


def page_cursor(answer: Mapping[str, Any]) -> str | None:
    """The ``pageCursor`` of ``links.next``, or None on the last page."""
    links = answer.get("links")
    following = links.get("next") if isinstance(links, dict) else None
    if not following:
        return None
    values = parse_qs(urlsplit(str(following)).query).get("pageCursor")
    if not values:
        raise ConnectorProviderUnavailableError("Productboard named a next page without a cursor.")
    return values[0]


class ProductboardClient:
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
                async for chunk in response.aiter_bytes():
                    body.extend(chunk)
                    if len(body) > MAX_ANSWER_BYTES:
                        raise ProductboardRefusedError("An answer of Productboard is too large.")
        except httpx.HTTPError as exc:
            raise ConnectorProviderUnavailableError("Productboard could not be reached.") from exc
        _check(response)
        try:
            answer = read_json(body, parse_float=str)
        except ValueError:
            answer = None
        if not isinstance(answer, dict):
            raise ConnectorProviderUnavailableError("Productboard sent an unreadable answer.")
        return answer


def _check(response: httpx.Response) -> None:
    status = response.status_code
    if status == 200:
        return
    if status == 429:
        raise ConnectorRateLimitError(
            "The call limit of Productboard is reached.",
            retry_after_seconds=parse_retry_after(response.headers, default_seconds=60),
        )
    if status == 401:
        raise ConnectorAuthError("Productboard refused the sign-in. Connect again.")
    if status == 403:
        raise ProductboardDeniedError(
            "Productboard denied access. Check the role and scopes of this sign-in."
        )
    if status in (308, 404, 410):
        raise ProductboardMissingError("Productboard does not have this any more.")
    if status in (400, 422):
        raise ProductboardRefusedError("Productboard did not accept the request.")
    raise ConnectorProviderUnavailableError("Productboard is not available now.")


@asynccontextmanager
async def productboard_client(
    credential: Mapping[str, Any], transport: httpx.AsyncBaseTransport | None = None
) -> AsyncIterator[ProductboardClient]:
    token = str(credential.get("access_token") or "").strip()
    if not token:
        raise ConnectorAuthError("The Productboard sign-in is missing. Connect again.")
    async with httpx.AsyncClient(
        timeout=TIMEOUT_SECONDS, transport=transport, follow_redirects=False
    ) as http:
        yield ProductboardClient(http, token)
