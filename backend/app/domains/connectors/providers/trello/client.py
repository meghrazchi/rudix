"""Calls to the Trello REST API: GET only, fixed hosts, error mapping, size limits.

The key and token travel in the ``Authorization`` header, never in an address.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from typing import Any
from urllib.parse import urljoin, urlsplit

import httpx

from app.domains.connectors.sdk.json_text import read_json
from app.domains.connectors.sdk.rate_limits import parse_retry_after
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
    ConnectorRateLimitError,
)

API_URL = "https://api.trello.com/1"
TIMEOUT_SECONDS = 60.0
MAX_ANSWER_BYTES = 20 * 1024 * 1024
# Trello counts calls in windows of ten seconds.
WINDOW_SECONDS = 10
MAX_REDIRECTS = 3
# Only these may be sent the sign-in.
_SIGNED_HOSTS = frozenset({"api.trello.com", "trello.com"})
_ME = "/members/me"
_FILE_DOMAINS = ("trello.com", "trellousercontent.com")


class TrelloNotFoundError(ConnectorContentError):
    """Trello says the board, card, or file does not exist."""


class TrelloClosedError(ConnectorPermissionError):
    """The token works, but its account may not open this."""

    def __init__(self) -> None:
        super().__init__(
            "Trello denied access to a chosen board. Check that the account of the token can "
            "open it, or remove it from the boards."
        )


class TrelloClient:
    def __init__(self, http: httpx.AsyncClient, key: str, token: str) -> None:
        self._http = http
        self._authorization = f'OAuth oauth_consumer_key="{key}", oauth_token="{token}"'

    async def get(self, path: str, **params: str | int) -> Any:
        """The JSON of one answer; every refusal of Trello is raised."""
        status, headers, body = await self._send(f"{API_URL}{path}", params, MAX_ANSWER_BYTES)
        if body is None:
            raise ConnectorContentError("The answer of Trello is too large.")
        if status == 401:
            # A dead token and a closed board get the same answer: ask who is signed in.
            if path == _ME:
                raise ConnectorAuthError(_DEAD_TOKEN)
            await self.get(_ME, fields="id")
            raise TrelloClosedError
        _check(status, headers, body)
        try:
            return read_json(body)
        except ValueError as exc:
            raise ConnectorProviderUnavailableError("Trello sent an unreadable answer.") from exc

    async def rows(self, path: str, **params: str | int) -> list[dict[str, Any]]:
        answer = await self.get(path, **params)
        if not isinstance(answer, list) or not all(isinstance(row, dict) for row in answer):
            raise ConnectorProviderUnavailableError("Trello sent an unreadable list.")
        return answer

    async def one(self, path: str, **params: str | int) -> dict[str, Any]:
        answer = await self.get(path, **params)
        if not isinstance(answer, dict):
            raise ConnectorProviderUnavailableError("Trello sent an unreadable answer.")
        return answer

    async def download(self, path: str, max_bytes: int) -> bytes | None:
        """The bytes of an uploaded file, or None when it is larger than ``max_bytes``."""
        url = f"{API_URL}{path}"
        for _ in range(MAX_REDIRECTS + 1):
            status, headers, body = await self._send(url, None, max_bytes)
            if status in (301, 302, 303, 307, 308):
                url = urljoin(url, headers.get("location", ""))
                continue
            if body is None:
                return None
            try:
                _check(status, headers, body)
            except ConnectorPermissionError as exc:
                # One file Trello does not hand out; the board itself was just read.
                raise ConnectorContentError("Trello does not hand out this file.") from exc
            return body
        raise ConnectorContentError("The Trello file was forwarded too often.")

    async def _send(
        self, url: str, params: Mapping[str, str | int] | None, max_bytes: int
    ) -> tuple[int, httpx.Headers, bytes | None]:
        host = _host(url)
        headers = {"Accept": "application/json"}
        if host in _SIGNED_HOSTS:
            headers["Authorization"] = self._authorization
        body = bytearray()
        try:
            async with self._http.stream("GET", url, params=params, headers=headers) as response:
                async for chunk in response.aiter_bytes():
                    body.extend(chunk)
                    if len(body) > max_bytes:
                        return response.status_code, response.headers, None
        except httpx.HTTPError as exc:
            raise ConnectorProviderUnavailableError("Trello could not be reached.") from exc
        return response.status_code, response.headers, bytes(body)


def _host(url: str) -> str:
    """The host of a Trello address; any other address is refused before it is called."""
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError as exc:
        raise ConnectorContentError("Trello named an unreadable address.") from exc
    host = parts.hostname or ""
    trusted = any(host == domain or host.endswith(f".{domain}") for domain in _FILE_DOMAINS)
    if parts.scheme != "https" or port not in (None, 443) or parts.username or not trusted:
        raise ConnectorContentError("Trello named an unexpected address for a file.")
    return host


_DEAD_TOKEN = "Trello refused the token. Enter a new token."


def _is_permission(body: bytes) -> bool:
    return b"permission" in body.lower()


def _check(status: int, headers: httpx.Headers, body: bytes) -> None:
    if status == 200:
        return
    if status == 429:
        raise ConnectorRateLimitError(
            "The call limit of Trello is reached.",
            retry_after_seconds=parse_retry_after(headers, default_seconds=WINDOW_SECONDS),
        )
    if status == 401 and not _is_permission(body):
        raise ConnectorAuthError(_DEAD_TOKEN)
    if status in (401, 403):
        raise TrelloClosedError
    if status == 404:
        raise TrelloNotFoundError("Trello does not have it any more.")
    if status in (408, 425) or status >= 500 or 300 <= status < 400:
        raise ConnectorProviderUnavailableError("Trello is not available now.")
    raise ConnectorContentError("Trello did not accept the request.")


@asynccontextmanager
async def trello_client(
    credential: Mapping[str, Any], transport: httpx.AsyncBaseTransport | None = None
) -> AsyncIterator[TrelloClient]:
    stored = credential.get("service_account_json")
    stored = stored if isinstance(stored, Mapping) else {}
    key = str(stored.get("api_key") or "").strip()
    token = str(stored.get("api_token") or "").strip()
    if not key or not token or '"' in key + token or not (key + token).isprintable():
        raise ConnectorAuthError("The Trello key or token is missing. Enter them again.")
    async with httpx.AsyncClient(
        timeout=TIMEOUT_SECONDS, transport=transport, follow_redirects=False
    ) as http:
        yield TrelloClient(http, key, token)
