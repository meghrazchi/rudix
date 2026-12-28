"""Calls to the Coda API: one fixed host, GET only, error mapping, size limits.

The token goes to this host only; redirects are not followed. The page export is not used: it is
a POST, which a read-only token may not call, and its file is read from another address.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable, Mapping
from contextlib import asynccontextmanager
from typing import Any

import httpx

from app.domains.connectors.sdk.json_text import read_json
from app.domains.connectors.sdk.memory import ScopedMemory
from app.domains.connectors.sdk.rate_limits import parse_retry_after
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
    ConnectorRateLimitError,
)

API_URL = "https://docs.superhuman.com/apis/v1"
TIMEOUT_SECONDS = 60.0
MAX_ANSWER_BYTES = 20 * 1024 * 1024
# The limits count in windows of six seconds.
LIMIT_SECONDS = 6
# "Listing docs: 4 requests per 6 seconds": lists of docs and folders keep this distance.
SECONDS_BETWEEN_LISTS = 1.6
MAX_LIST_PAGES = 200

Pace = ScopedMemory[float]


class CodaRefusedError(ConnectorContentError):
    """Coda did not accept the request, or does not know what it names."""


class CodaMissingError(CodaRefusedError):
    """HTTP 404 or 410."""


class CodaTooLargeError(CodaRefusedError):
    """The answer is there, but larger than Rudix reads at once."""


class CodaDeniedError(ConnectorPermissionError):
    """HTTP 403: the token may not read this one thing."""


class CodaClient:
    def __init__(
        self, http: httpx.AsyncClient, credential: Mapping[str, Any], pace: Pace, token: str
    ) -> None:
        self._http = http
        self._credential = dict(credential)
        self._pace = pace
        self._token = token

    async def wait_for_list(self) -> None:
        now = asyncio.get_running_loop().time()
        turn = max(now, self._pace.get(self._credential, "lists") or now)
        self._pace.put(self._credential, "lists", turn + SECONDS_BETWEEN_LISTS)
        if turn > now:
            await asyncio.sleep(turn - now)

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
                        raise CodaTooLargeError("The answer of Coda is too large.")
        except httpx.HTTPError as exc:
            raise ConnectorProviderUnavailableError("Coda could not be reached.") from exc
        _check(response)
        try:
            answer = read_json(body)
        except ValueError:
            answer = None
        if not isinstance(answer, dict):
            raise ConnectorProviderUnavailableError("Coda sent an unreadable answer.")
        return answer

    async def page(
        self, path: str, query: Mapping[str, str], token: str | None
    ) -> tuple[list[dict[str, Any]], str | None]:
        """One page of a list and the token of the next one."""
        answer = await self.get(path, {**query, **({"pageToken": token} if token else {})})
        items = dicts(answer.get("items"))
        following = str(answer.get("nextPageToken") or "") or None
        if following is not None and following == token:
            raise ConnectorProviderUnavailableError("Coda repeated a page.")
        return items, following

    async def every(
        self,
        path: str,
        query: Mapping[str, str],
        *,
        enough: Callable[[list[dict[str, Any]]], bool] = lambda _: False,
    ) -> list[dict[str, Any]]:
        """A whole list; never a part of one, unless ``enough`` says that the rest is not used."""
        found: list[dict[str, Any]] = []
        token: str | None = None
        seen: set[str] = set()
        for _ in range(MAX_LIST_PAGES):
            items, token = await self.page(path, query, token)
            found += items
            if token is None or enough(found):
                return found
            if token in seen:
                break
            seen.add(token)
        raise ConnectorProviderUnavailableError("A Coda list does not end.")


def dicts(value: object) -> list[dict[str, Any]]:
    if not isinstance(value, list) or not all(isinstance(entry, dict) for entry in value):
        raise ConnectorProviderUnavailableError("Coda left out a list.")
    return value


def _check(response: httpx.Response) -> None:
    status = response.status_code
    if status == 200:
        return
    if status == 429:
        raise ConnectorRateLimitError(
            "The call limit of Coda is reached.",
            retry_after_seconds=parse_retry_after(response.headers, default_seconds=LIMIT_SECONDS),
        )
    if status == 401:
        raise ConnectorAuthError("Coda refused the API token. Connect again.")
    if status == 403:
        raise CodaDeniedError(
            "Coda denied access. Check that the API token can read the chosen docs."
        )
    if status in (404, 410):
        raise CodaMissingError("Coda does not have this any more.")
    if status >= 500 or status in (408, 425) or status < 400:
        raise ConnectorProviderUnavailableError("Coda is not available now.")
    raise CodaRefusedError("Coda did not accept the request.")


@asynccontextmanager
async def coda_client(
    credential: Mapping[str, Any], pace: Pace, transport: httpx.AsyncBaseTransport | None = None
) -> AsyncIterator[CodaClient]:
    token = str(credential.get("api_token") or credential.get("access_token") or "").strip()
    if not token:
        raise ConnectorAuthError("The Coda API token is missing. Connect again.")
    async with httpx.AsyncClient(
        timeout=TIMEOUT_SECONDS, transport=transport, follow_redirects=False
    ) as http:
        yield CodaClient(http, credential, pace, token)


async def workspace_of_key(client: CodaClient) -> str:
    answer = await client.get("whoami")
    workspace = answer.get("workspace")
    found = str(workspace.get("id") or "") if isinstance(workspace, dict) else ""
    if not found:
        raise ConnectorProviderUnavailableError("Coda did not name the workspace of the token.")
    return found
