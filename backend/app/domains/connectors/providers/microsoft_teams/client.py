"""Microsoft Graph calls for Teams: errors, link checks, paging limits, size limits."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any
from urllib.parse import quote, unquote, urlsplit

import httpx

from app.domains.connectors.providers.microsoft_teams.config import ChannelRef
from app.domains.connectors.sdk.json_text import read_json
from app.domains.connectors.sdk.rate_limits import raise_for_rate_limit
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
)

GRAPH_HOST = "graph.microsoft.com"
GRAPH_BASE = f"https://{GRAPH_HOST}/v1.0"
MAX_MESSAGES_PER_PAGE = 50
_TIMEOUT_SECONDS = 30.0
_MAX_RESPONSE_BYTES = 50 * 1024 * 1024
_MAX_NESTED_PAGES = 200
_LOST_TOKEN_CODES = frozenset({"syncstatenotfound", "syncstateinvalid", "resyncrequired"})


class GraphNotFoundError(ConnectorPermissionError):
    """404: deleted, or hidden from the signed-in person."""


class GraphBadRequestError(ConnectorContentError):
    """400: for a delta call, a token that Graph no longer understands."""


class DeltaTokenLostError(ConnectorContentError):
    """The delta token expired or was dropped (410); the channel must be read again."""


def _error_code(body: bytes) -> str:
    try:
        error = read_json(body).get("error")
        return str(error.get("code") or "").lower()
    except (ValueError, AttributeError):
        return ""


def _raise_for_status(response: httpx.Response, body: bytes) -> None:
    status = response.status_code
    if status == 200:
        return
    raise_for_rate_limit(status, dict(response.headers))
    if status == 401:
        raise ConnectorAuthError("Microsoft Graph returned 401: the sign-in is no longer valid")
    if status == 410 or (400 <= status < 500 and _error_code(body) in _LOST_TOKEN_CODES):
        raise DeltaTokenLostError("Microsoft Graph no longer knows the change token")
    if status == 403:
        raise ConnectorPermissionError("Microsoft Graph returned 403: no access to this source")
    if status == 404:
        raise GraphNotFoundError("Microsoft Graph returned 404: the source was not found")
    if status == 400:
        raise GraphBadRequestError("Microsoft Graph returned 400: the request was rejected")
    if status >= 500:
        raise ConnectorProviderUnavailableError(f"Microsoft Graph returned {status}")
    # Redirects end up here too: they are never followed, so the token stays with Graph.
    raise ConnectorContentError(f"Microsoft Graph returned an unexpected status {status}")


def checked_link(url: object, *, within: tuple[str, ...]) -> str:
    """``url`` when it is a Graph link whose path holds every part of ``within``."""
    text = url if isinstance(url, str) else ""
    try:
        parts = urlsplit(text)
        path = unquote(parts.path)
    except ValueError:
        parts, path = urlsplit(""), ""
    if (
        parts.scheme != "https"
        or parts.netloc.lower() != GRAPH_HOST
        or not path.startswith("/v1.0/")
        or ".." in path
        or any(part.lower() not in path.lower() for part in within)
    ):
        raise ConnectorContentError("Microsoft Graph returned a link outside the expected source")
    return text


def next_link(data: dict[str, Any], *, current: str, within: tuple[str, ...]) -> str | None:
    raw = data.get("@odata.nextLink")
    if raw is None:
        return None
    link = checked_link(raw, within=within)
    if link == current:
        raise ConnectorContentError("Microsoft Graph returned the same page link again")
    return link


def rows(data: dict[str, Any], key: str = "value") -> list[dict[str, Any]]:
    values = data.get(key)
    if not isinstance(values, list) or not all(isinstance(row, dict) for row in values):
        raise ConnectorContentError(f"Microsoft Graph sent a page without a usable '{key}' list")
    return values


def channel_url(channel: ChannelRef) -> str:
    return f"{GRAPH_BASE}/teams/{channel.team_id}/channels/{quote(channel.channel_id, safe='')}"


class GraphSession:
    """Calls made with one access token."""

    def __init__(self, http: httpx.AsyncClient, access_token: str) -> None:
        self._http = http
        self._headers = {
            "Authorization": f"Bearer {access_token}",
            "Accept": "application/json",
            # Without this, shared channels and event messages come back as unknown values.
            "Prefer": "include-unknown-enum-members",
        }

    async def get(self, url: str) -> dict[str, Any]:
        checked_link(url, within=())
        body = bytearray()
        try:
            async with self._http.stream("GET", url, headers=self._headers) as response:
                async for chunk in response.aiter_bytes():
                    body += chunk
                    if len(body) > _MAX_RESPONSE_BYTES:
                        raise ConnectorContentError("A Microsoft Graph answer is too large")
        except httpx.HTTPError as exc:
            raise ConnectorProviderUnavailableError(
                f"Microsoft Graph could not be reached ({exc.__class__.__name__})"
            ) from exc
        _raise_for_status(response, bytes(body))
        try:
            data = read_json(body)
        except ValueError as exc:
            raise ConnectorProviderUnavailableError("Microsoft Graph sent invalid JSON") from exc
        if not isinstance(data, dict):
            raise ConnectorProviderUnavailableError("Microsoft Graph sent an unexpected answer")
        return data

    async def all_rows(self, url: str, *, within: tuple[str, ...]) -> list[dict[str, Any]]:
        """Every row of a short list; an endless list is an error, not a cut."""
        result: list[dict[str, Any]] = []
        current: str | None = url
        for _ in range(_MAX_NESTED_PAGES):
            if current is None:
                return result
            data = await self.get(current)
            result.extend(rows(data))
            current = next_link(data, current=current, within=within)
        if current is not None:
            raise ConnectorContentError("A Microsoft Graph list has too many pages")
        return result

    async def channel(self, channel: ChannelRef) -> dict[str, Any]:
        return await self.get(f"{channel_url(channel)}?$select=id,displayName,membershipType")

    async def message(self, channel: ChannelRef, message_id: str) -> dict[str, Any]:
        return await self.get(f"{channel_url(channel)}/messages/{message_id}")

    async def replies(self, channel: ChannelRef, message_id: str) -> list[dict[str, Any]]:
        url = f"{channel_url(channel)}/messages/{message_id}/replies?$top={MAX_MESSAGES_PER_PAGE}"
        return await self.all_rows(url, within=(channel.team_id, channel.channel_id))


class GraphClient:
    def __init__(self, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._transport = transport

    @asynccontextmanager
    async def session(self, credential: dict[str, Any]) -> AsyncIterator[GraphSession]:
        access_token = str(credential.get("access_token") or "").strip()
        if not access_token:
            raise ConnectorAuthError("The Microsoft credential has no access token")
        async with httpx.AsyncClient(
            timeout=_TIMEOUT_SECONDS, transport=self._transport, follow_redirects=False
        ) as http:
            yield GraphSession(http, access_token)
