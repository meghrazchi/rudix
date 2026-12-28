"""Slack Web API calls: errors, waiting for rate limits, and file downloads.

Slack answers most errors with HTTP 200 and ``ok: false``. The token goes only to
``slack.com/api`` and ``files.slack.com``, and redirects are never followed.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

import httpx

from app.domains.connectors.sdk.json_text import whole_characters
from app.domains.connectors.sdk.rate_limits import parse_retry_after
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
    ConnectorRateLimitError,
)

_API = "https://slack.com/api/"
_FILE_HOST = "files.slack.com"
_TIMEOUT = httpx.Timeout(30.0, connect=10.0)
_AUTH_CODES = frozenset(
    {
        "account_inactive",
        "invalid_auth",
        "not_allowed_token_type",
        "not_authed",
        "token_expired",
        "token_revoked",
    }
)
_RATE_CODES = frozenset({"rate_limited", "ratelimited"})
_UNAVAILABLE_CODES = frozenset(
    {
        "external_channel_migrating",
        "fatal_error",
        "internal_error",
        "invalid_cursor",
        "org_login_required",
        "request_timeout",
        "service_unavailable",
        "team_added_to_org",
    }
)
_CONTENT_CODES = frozenset({"file_deleted", "file_not_found", "not_visible", "thread_not_found"})
_PAGE_SIZE_CODES = frozenset({"invalid_arguments", "invalid_limit"})
_SMALL_PAGE = 15  # The most messages Slack gives to unlisted apps per call.

Sleep = Callable[[float], Awaitable[None]]


class SlackPermissionError(ConnectorPermissionError):
    """Slack refused a call; ``code`` is Slack's error code."""

    def __init__(self, method: str, code: str) -> None:
        super().__init__(f"Slack refused {method} ({code}).")
        self.code = code


class SlackContentError(ConnectorContentError):
    """One thread or file cannot be read; ``code`` is Slack's error code."""

    def __init__(self, method: str, code: str) -> None:
        super().__init__(f"Slack could not return this item for {method} ({code}).")
        self.code = code


@dataclass
class Patience:
    """Short waits while reading channel members, which the sync engine does not repeat."""

    seconds_left: float = 300.0
    longest_wait: int = 60
    sleep: Sleep = asyncio.sleep

    async def wait(self, error: ConnectorRateLimitError) -> None:
        seconds = error.retry_after_seconds
        if seconds > min(self.longest_wait, self.seconds_left):
            raise error
        self.seconds_left -= seconds
        await self.sleep(seconds)


def _raise_for_code(method: str, raw_code: object, response: httpx.Response) -> None:
    code = str(raw_code)
    if re.fullmatch(r"[a-z0-9_]{1,64}", code) is None:
        code = "unknown_error"
    if code in _RATE_CODES:
        raise _rate_limited(method, response)
    if code in _AUTH_CODES:
        raise ConnectorAuthError(f"Slack rejected the sign-in ({code}). Connect Slack again.")
    if code in _UNAVAILABLE_CODES:
        raise ConnectorProviderUnavailableError(f"Slack could not answer {method} ({code}).")
    if code in _CONTENT_CODES:
        raise SlackContentError(method, code)
    raise SlackPermissionError(method, code)


def _rate_limited(method: str, response: httpx.Response) -> ConnectorRateLimitError:
    return ConnectorRateLimitError(
        f"Slack limits {method}.", retry_after_seconds=parse_retry_after(response.headers)
    )


def _raise_for_status(method: str, response: httpx.Response) -> None:
    status = response.status_code
    if status == 200:
        return
    if status == 429:
        raise _rate_limited(method, response)
    if status == 401:
        raise ConnectorAuthError("Slack rejected the sign-in (HTTP 401). Connect Slack again.")
    if status in (403, 404):
        raise SlackPermissionError(method, f"http_{status}")
    raise ConnectorProviderUnavailableError(f"Slack answered {method} with HTTP {status}.")


def next_cursor(data: dict[str, Any]) -> str | None:
    metadata = data.get("response_metadata")
    value = metadata.get("next_cursor") if isinstance(metadata, dict) else None
    return value if isinstance(value, str) and value else None


def bad_answer(method: str, problem: str) -> ConnectorProviderUnavailableError:
    return ConnectorProviderUnavailableError(f"Unexpected answer of {method}: {problem}.")


def rows(method: str, data: dict[str, Any], field: str) -> list[Any]:
    value = data.get(field)
    if not isinstance(value, list):
        raise bad_answer(method, f"no {field}")
    return value


class SlackClient:
    def __init__(
        self,
        token: str,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        patience: Patience | None = None,
    ) -> None:
        self._headers = {"Authorization": f"Bearer {token}"}
        self._transport = transport
        self._patience = patience

    def _http(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            timeout=_TIMEOUT, transport=self._transport, follow_redirects=False
        )

    async def call(self, method: str, **params: str | int | None) -> dict[str, Any]:
        while True:
            try:
                return await self._call(method, params)
            except ConnectorRateLimitError as exc:
                if self._patience is None:
                    raise
                await self._patience.wait(exc)

    async def _call(self, method: str, params: dict[str, str | int | None]) -> dict[str, Any]:
        query = {name: value for name, value in params.items() if value is not None}
        try:
            async with self._http() as http:
                response = await http.get(_API + method, params=query, headers=self._headers)
        except httpx.HTTPError as exc:
            raise ConnectorProviderUnavailableError(
                f"Slack could not be reached for {method} ({type(exc).__name__})."
            ) from None
        _raise_for_status(method, response)
        try:
            data = whole_characters(response.json())
        except ValueError:
            raise bad_answer(method, "not JSON") from None
        if not isinstance(data, dict):
            raise bad_answer(method, "not an object")
        if data.get("ok") is not True:
            _raise_for_code(method, data.get("error"), response)
        return data

    async def messages(self, method: str, limit: int, **params: str | None) -> dict[str, Any]:
        """A page of messages; asks again for 15 when Slack does not accept the page size."""
        try:
            return await self.call(method, limit=limit, **params)
        except SlackPermissionError as exc:
            if exc.code not in _PAGE_SIZE_CODES or limit <= _SMALL_PAGE:
                raise
        return await self.call(method, limit=_SMALL_PAGE, **params)

    async def listing(self, method: str, field: str, limit: int, **params: str) -> list[Any]:
        """Every row of a cursor-paged list."""
        found: list[Any] = []
        cursor: str | None = None
        used: set[str] = set()
        while True:
            data = await self.call(method, limit=limit, cursor=cursor, **params)
            found.extend(rows(method, data, field))
            cursor = next_cursor(data)
            if cursor is None:
                return found
            if cursor in used:
                raise bad_answer(method, "the paging cursor repeats")
            used.add(cursor)

    async def download(self, url: object, *, max_bytes: int) -> tuple[bytes, str]:
        """The bytes and content type of a file that Slack itself hosts."""
        if not isinstance(url, str) or not _is_slack_file_url(url):
            raise ConnectorContentError("The file is not hosted by Slack.")
        try:
            async with (
                self._http() as http,
                http.stream("GET", url, headers=self._headers) as response,
            ):
                if response.is_redirect:
                    raise ConnectorContentError("Slack redirected the file download.")
                _raise_for_status("file download", response)
                content = bytearray()
                async for chunk in response.aiter_bytes():
                    content.extend(chunk)
                    if len(content) > max_bytes:
                        raise ConnectorContentError("The file is larger than allowed.")
                kind = response.headers.get("content-type", "").split(";")[0].strip().lower()
                return bytes(content), kind
        except (httpx.HTTPError, httpx.InvalidURL) as exc:
            raise ConnectorProviderUnavailableError(
                f"The Slack file could not be downloaded ({type(exc).__name__})."
            ) from None


def _is_slack_file_url(url: str) -> bool:
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return False
    return (
        parts.scheme == "https"
        and parts.hostname == _FILE_HOST
        and port in (None, 443)
        and parts.username is None
    )
