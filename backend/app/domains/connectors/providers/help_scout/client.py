"""Read-only HTTP calls to the Help Scout Docs API and Inbox API.

The two hosts are fixed. Every request is a GET, but for the one POST that exchanges the app
ID and secret for an access token. Redirects are not followed and no address from an answer
is requested, so a key or token cannot leave its host.
"""

from __future__ import annotations

import base64
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any

import httpx

from app.domains.connectors.providers.help_scout.config import Keys
from app.domains.connectors.sdk.json_text import read_json
from app.domains.connectors.sdk.memory import ScopedMemory
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorContentError,
    ConnectorProviderUnavailableError,
    ConnectorRateLimitError,
)

DOCS_HOST = "docsapi.helpscout.net"
INBOX_HOST = "api.helpscout.net"
TOKEN_PATH = "/v2/oauth2/token"
TIMEOUT_SECONDS = 30.0
MAX_RESPONSE_BYTES = 10 * 1024 * 1024
MAX_LIST_PAGES = 200
_DEFAULT_WAIT = 60


class HelpScoutNotFoundError(ConnectorContentError):
    """The record does not exist (any more), or was merged into another one."""


class HelpScoutDeniedError(ConnectorContentError):
    """Help Scout does not let this key or app read the record."""


class HelpScoutTooLargeError(ConnectorContentError):
    """The answer is over the size limit."""


# A clear "not for you (any more)": what is behind it must not keep its readers.
CLOSED = (HelpScoutDeniedError, HelpScoutNotFoundError)


def _wait(headers: httpx.Headers) -> int:
    for name in ("x-ratelimit-retry-after", "retry-after"):
        value = headers.get(name, "").strip()
        if value.isascii() and value.isdigit():
            return max(1, min(int(value), 86_400))
    return _DEFAULT_WAIT


def _check(status: int, headers: httpx.Headers) -> None:
    if status == 200:
        return
    if status == 429:
        wait = _wait(headers)
        raise ConnectorRateLimitError(f"Help Scout asks to wait {wait}s.", retry_after_seconds=wait)
    if status == 401:
        raise ConnectorAuthError("Help Scout rejected the key or token. Connect again.")
    if status == 402:
        raise ConnectorAuthError("Help Scout suspended the Docs API key. Connect with a new one.")
    if status in (301, 404, 410):
        raise HelpScoutNotFoundError("The Help Scout record was not found.")
    if status == 403:
        raise HelpScoutDeniedError("Help Scout refused to give this record.")
    if status in (400, 422):
        raise ConnectorContentError("Help Scout refused to give this record.")
    raise ConnectorProviderUnavailableError(f"Help Scout returned status {status}")


async def _read(http: httpx.AsyncClient, request: httpx.Request) -> dict[str, Any]:
    body = bytearray()
    try:
        response = await http.send(request, stream=True)
        try:
            _check(response.status_code, response.headers)
            async for chunk in response.aiter_bytes():
                body.extend(chunk)
                if len(body) > MAX_RESPONSE_BYTES:
                    raise HelpScoutTooLargeError("The Help Scout answer is too large.")
        finally:
            await response.aclose()
    except httpx.HTTPError as exc:
        raise ConnectorProviderUnavailableError("The Help Scout request failed.") from exc
    try:
        data = read_json(body)
    except ValueError as exc:
        raise ConnectorProviderUnavailableError("The Help Scout answer is not JSON.") from exc
    if not isinstance(data, dict):
        raise ConnectorProviderUnavailableError("The Help Scout answer is not a record.")
    return data


@dataclass
class HelpScoutClient:
    """Both APIs for one connection, during one adapter call."""

    keys: Keys
    credential: Mapping[str, Any]
    tokens: ScopedMemory[str]
    docs_http: httpx.AsyncClient
    inbox_http: httpx.AsyncClient
    requests: int = 0
    _token: str | None = None

    async def docs(
        self, path: str, params: Mapping[str, str | int] | None = None
    ) -> dict[str, Any]:
        self.requests += 1
        pair = base64.b64encode(f"{self.keys.docs_api_key}:X".encode()).decode()
        request = self.docs_http.build_request(
            "GET", path, params=dict(params or {}), headers={"Authorization": f"Basic {pair}"}
        )
        return await _read(self.docs_http, request)

    async def inbox(
        self, path: str, params: Mapping[str, str | int] | None = None
    ) -> dict[str, Any]:
        token, remembered = await self._access_token()
        try:
            return await self._inbox_get(path, params, token)
        except ConnectorAuthError:
            if not remembered:
                raise
        # A remembered token may have ended; one new one is asked for.
        self._forget_token()
        token, _ = await self._access_token()
        return await self._inbox_get(path, params, token)

    async def _inbox_get(
        self, path: str, params: Mapping[str, str | int] | None, token: str
    ) -> dict[str, Any]:
        self.requests += 1
        request = self.inbox_http.build_request(
            "GET", path, params=dict(params or {}), headers={"Authorization": f"Bearer {token}"}
        )
        return await _read(self.inbox_http, request)

    def remembered(self, name: str) -> str | None:
        """A value kept for this connection and these keys."""
        if not self._scoped():
            return None
        return self.tokens.get(dict(self.credential), (name, self.keys.fingerprint))

    def remember(self, name: str, value: str) -> None:
        if self._scoped():
            self.tokens.put(dict(self.credential), (name, self.keys.fingerprint), value)

    def _scoped(self) -> bool:
        return bool(self.credential.get("connection_scope"))

    def _forget_token(self) -> None:
        self._token = None
        if self._scoped():
            self.tokens.pop(dict(self.credential), self.keys.fingerprint)

    async def _access_token(self) -> tuple[str, bool]:
        """The token, and whether it is one from before this request."""
        if self._token:
            return self._token, True
        if self._scoped():
            stored = self.tokens.get(dict(self.credential), self.keys.fingerprint)
            if stored:
                self._token = stored
                return stored, True
        self.requests += 1
        request = self.inbox_http.build_request(
            "POST",
            TOKEN_PATH,
            data={
                "grant_type": "client_credentials",
                "client_id": self.keys.app_id,
                "client_secret": self.keys.app_secret,
            },
        )
        try:
            data = await _read(self.inbox_http, request)
        except (ConnectorContentError, ConnectorAuthError) as exc:
            raise ConnectorAuthError(
                "Help Scout rejected the app ID or secret. Connect again."
            ) from exc
        token = data.get("access_token")
        if (
            not isinstance(token, str)
            or not token
            or not token.isascii()
            or not token.isprintable()
        ):
            raise ConnectorProviderUnavailableError("Help Scout sent no access token.")
        self._token = token
        if self._scoped():
            self.tokens.put(dict(self.credential), self.keys.fingerprint, token)
        return token, False


@asynccontextmanager
async def helpscout_client(
    keys: Keys,
    credential: Mapping[str, Any],
    tokens: ScopedMemory[str],
    transport: httpx.AsyncBaseTransport | None = None,
) -> AsyncIterator[HelpScoutClient]:
    async with httpx.AsyncClient(
        base_url=f"https://{DOCS_HOST}",
        headers={"Accept": "application/json"},
        timeout=TIMEOUT_SECONDS,
        transport=transport,
        follow_redirects=False,
    ) as docs_http:
        async with httpx.AsyncClient(
            base_url=f"https://{INBOX_HOST}",
            headers={"Accept": "application/json"},
            timeout=TIMEOUT_SECONDS,
            transport=transport,
            follow_redirects=False,
        ) as inbox_http:
            yield HelpScoutClient(keys, credential, tokens, docs_http, inbox_http)


def listed(data: Mapping[str, Any], name: str) -> tuple[list[dict[str, Any]], int]:
    """The rows of a Docs list and how many pages it has."""
    wrapper = data.get(name, data)
    rows = wrapper.get("items") if isinstance(wrapper, Mapping) else None
    pages = wrapper.get("pages") if isinstance(wrapper, Mapping) else None
    if (
        not isinstance(rows, list)
        or not all(isinstance(row, dict) for row in rows)
        or type(pages) is not int
    ):
        # Skipping a broken answer would look like removed items.
        raise ConnectorProviderUnavailableError("The Help Scout answer is not the expected list.")
    return rows, pages


def count_of(data: Mapping[str, Any], name: str) -> int | None:
    """How many entries a Docs list has on all its pages."""
    wrapper = data.get(name, data)
    count = wrapper.get("count") if isinstance(wrapper, Mapping) else None
    return count if type(count) is int else None


def record(data: Mapping[str, Any], name: str) -> dict[str, Any]:
    """One Docs record; its documentation names the wrapper in two ways."""
    for key in (name, "item"):
        value = data.get(key)
        if isinstance(value, dict):
            return value
    return dict(data)
