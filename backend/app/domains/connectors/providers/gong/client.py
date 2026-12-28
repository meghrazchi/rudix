"""Gong HTTP calls: the company's own host, error mapping, pace, size limits.

POST is used only by the two read calls that take their filter as JSON.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Mapping, Sequence
from types import TracebackType
from typing import Any

import httpx

from app.domains.connectors.providers.gong.config import GongSignIn
from app.domains.connectors.sdk.json_text import read_json
from app.domains.connectors.sdk.rate_limits import parse_retry_after
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
    ConnectorRateLimitError,
)

_TIMEOUT = 30.0
# Three requests a second, for everything the company connected.
_PACE_SECONDS = 0.35
_LONGEST_PAUSE = 5
_MAX_BYTES = 40 * 1024 * 1024
_MAX_PAGES = 300
_SCOPE = re.compile(r"\bapi:[a-z-]+:|\bscopes?\b", re.IGNORECASE)


class GongNotFoundError(ConnectorContentError):
    """No call fits, or calls asked for by id are gone or not processed yet."""

    def __init__(self, details: str) -> None:
        super().__init__("Gong does not have this call.")
        self._details = details

    def named(self, ids: Sequence[str]) -> set[str]:
        """Which of ``ids`` the answer speaks of."""
        return set(re.findall(r"[0-9]+", self._details)).intersection(ids)


class GongRefusedError(ConnectorPermissionError):
    """HTTP 400, also what Gong answers to an expired cursor."""


class GongClient:
    def __init__(
        self, sign_in: GongSignIn, transport: httpx.AsyncBaseTransport | None = None
    ) -> None:
        self._base = sign_in.base
        self._headers = {"Authorization": f"Bearer {sign_in.token}"}
        self._http = httpx.AsyncClient(
            timeout=_TIMEOUT, transport=transport, follow_redirects=False
        )
        self._started = False

    async def __aenter__(self) -> GongClient:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        await self._http.aclose()

    # -- calls -------------------------------------------------------------------------

    async def list_calls(
        self, *, workspace: str, first: str, last: str, cursor: str | None
    ) -> tuple[list[dict[str, Any]], str | None]:
        """One page of the calls that started from ``first`` on and before ``last``."""
        body = _calls_body({"workspaceId": workspace, "fromDateTime": first, "toDateTime": last})
        try:
            data = await self._ask("POST", "/v2/calls/extensive", body=_with(body, cursor))
        except GongNotFoundError as exc:
            if cursor:
                raise ConnectorProviderUnavailableError("A Gong list ended too early.") from exc
            return [], None  # how Gong says that there are no calls in this time
        return _page(data, "calls", cursor)

    async def calls(self, ids: Sequence[str]) -> list[dict[str, Any]]:
        body = _calls_body({"callIds": list(ids)})
        return await self._everything("POST", "/v2/calls/extensive", "calls", body=body)

    async def transcripts(self, ids: Sequence[str]) -> list[dict[str, Any]]:
        body = {"filter": {"callIds": list(ids)}}
        return await self._everything("POST", "/v2/calls/transcript", "callTranscripts", body=body)

    # -- the company -------------------------------------------------------------------

    async def workspaces(self) -> list[dict[str, Any]]:
        return _rows(await self._ask("GET", "/v2/workspaces"), "workspaces")

    async def users(self) -> list[dict[str, Any]]:
        return await self._everything("GET", "/v2/users", "users")

    async def permission_profiles(self, workspace: str) -> list[dict[str, Any]]:
        params = {"workspaceId": workspace}
        return _rows(await self._ask("GET", "/v2/all-permission-profiles", params), "profiles")

    async def profile_users(self, profile: str) -> list[dict[str, Any]]:
        params = {"profileId": profile}
        return _rows(await self._ask("GET", "/v2/permission-profile/users", params), "users")

    # -- requests ----------------------------------------------------------------------

    async def _everything(
        self, method: str, path: str, name: str, *, body: Mapping[str, Any] | None = None
    ) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        cursor: str | None = None
        for _ in range(_MAX_PAGES):
            if body is None:
                data = await self._ask(method, path, {"cursor": cursor} if cursor else None)
            else:
                data = await self._ask(method, path, body=_with(body, cursor))
            found, cursor = _page(data, name, cursor)
            rows += found
            if cursor is None:
                return rows
        raise ConnectorProviderUnavailableError("A Gong list does not end.")

    async def _ask(
        self,
        method: str,
        path: str,
        params: Mapping[str, str] | None = None,
        *,
        body: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        if self._started:
            await asyncio.sleep(_PACE_SECONDS)
        self._started = True
        try:
            content = await self._send(method, path, params, body)
        except ConnectorRateLimitError as exc:
            if exc.retry_after_seconds > _LONGEST_PAUSE:
                raise
            await asyncio.sleep(exc.retry_after_seconds)
            content = await self._send(method, path, params, body)
        try:
            data = read_json(content)
        except ValueError as exc:
            raise ConnectorProviderUnavailableError("Gong sent an unreadable answer.") from exc
        if not isinstance(data, dict):
            raise ConnectorProviderUnavailableError("Gong sent an unexpected answer.")
        return data

    async def _send(
        self,
        method: str,
        path: str,
        params: Mapping[str, str] | None,
        body: Mapping[str, Any] | None,
    ) -> bytes:
        content = bytearray()
        try:
            async with self._http.stream(
                method, self._base + path, params=params, json=body, headers=self._headers
            ) as response:
                async for chunk in response.aiter_bytes():
                    content.extend(chunk)
                    if len(content) > _MAX_BYTES:
                        raise ConnectorContentError("The answer of Gong is too large.")
        except httpx.HTTPError as exc:
            raise ConnectorProviderUnavailableError("Gong is unreachable.") from exc
        if response.status_code != 200:
            raise _error(response, content.decode("utf-8", "replace"))
        return bytes(content)


def _calls_body(chosen: Mapping[str, Any]) -> dict[str, Any]:
    return {"filter": dict(chosen), "contentSelector": {"exposedFields": {"parties": True}}}


def _with(body: Mapping[str, Any], cursor: str | None) -> dict[str, Any]:
    return {**body, "cursor": cursor} if cursor else dict(body)


def _rows(data: Mapping[str, Any], name: str) -> list[dict[str, Any]]:
    rows = data.get(name)
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise ConnectorProviderUnavailableError("Gong sent an incomplete answer.")
    return rows


def _page(
    data: Mapping[str, Any], name: str, cursor: str | None
) -> tuple[list[dict[str, Any]], str | None]:
    """The rows of a page, and the cursor of the page after it."""
    rows, records = _rows(data, name), data.get("records")
    if not isinstance(records, dict):
        raise ConnectorProviderUnavailableError("Gong sent an incomplete page.")
    following = records.get("cursor") or None
    if following is not None and (not isinstance(following, str) or following == cursor):
        raise ConnectorProviderUnavailableError("Gong repeated a page.")
    return rows, following


def _error(response: httpx.Response, text: str) -> Exception:
    """What went wrong. The words of Gong may name calls, so they are never repeated."""
    status = response.status_code
    if status == 401 and _SCOPE.search(text):
        return ConnectorPermissionError("The Gong app lacks a scope. Add it and connect again.")
    if status == 401:
        return ConnectorAuthError("Gong access is invalid or was revoked. Connect again.")
    if status == 429:
        return ConnectorRateLimitError(
            "Gong asks to wait before the next request.",
            retry_after_seconds=parse_retry_after(response.headers),
        )
    if status == 404 and '"errors"' in text:  # any other 404 does not come from the API
        return GongNotFoundError(text)
    if status == 400:
        return GongRefusedError("Gong refused the request.")
    if status in (404, 408, 425) or not 400 <= status < 500:
        return ConnectorProviderUnavailableError(f"Gong answered with status {status}.")
    return ConnectorPermissionError("Gong refused to show the calls.")
