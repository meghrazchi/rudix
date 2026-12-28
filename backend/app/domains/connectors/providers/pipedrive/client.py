"""Read-only calls to one company's Pipedrive API, with error mapping and size limits."""

from __future__ import annotations

import asyncio
import math
from collections.abc import Awaitable, Callable, Mapping
from typing import Any
from urllib.parse import urljoin, urlsplit

import httpx

from app.core.egress_guard import EgressBlockedError, check_url_syntax
from app.domains.connectors.sdk.json_text import read_json
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
    ConnectorRateLimitError,
)

MAX_RESPONSE_BYTES = 20 * 1024 * 1024
MAX_FILE_BYTES = 25 * 1024 * 1024
_TIMEOUT = 30.0
_MAX_REDIRECTS = 3
_REDIRECTS = frozenset({301, 302, 303, 307, 308})
# The daily token budget resets at a time the answer does not name.
DAILY_RETRY_SECONDS = 3600
_MAX_INLINE_WAIT = 10
_RATE_RETRIES = 3

Params = Mapping[str, str | int]


class PipedriveNotFoundError(ConnectorContentError):
    """The record does not exist, or the connected person cannot see it."""


def rate_limit_wait(headers: httpx.Headers) -> int:
    """Seconds to wait. A 429 with room left in the burst window means the day is used up."""
    left = headers.get("x-ratelimit-remaining", "").strip()
    if left and left != "0" and "retry-after" not in headers:
        return DAILY_RETRY_SECONDS
    for name in ("retry-after", "x-ratelimit-reset"):
        try:
            return max(1, math.ceil(float(headers.get(name, ""))))
        except (ValueError, OverflowError):
            continue
    return 2


class PipedriveClient:
    """One client per adapter call; the token goes to ``origin`` only."""

    def __init__(
        self,
        origin: str,
        token: str,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        sleep: Callable[[float], Awaitable[None]] | None = None,
    ) -> None:
        self.origin = origin
        self._headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
        self._transport = transport
        self._sleep = sleep

    async def get(self, path: str, params: Params | None = None) -> dict[str, Any]:
        """``path`` starts with ``/api/``. The answer of a successful call."""
        content = await self._waiting(f"{self.origin}{path}", params, is_file=False)
        try:
            payload = read_json(content)
        except ValueError:
            payload = None
        if not isinstance(payload, dict) or payload.get("success") is not True:
            raise ConnectorProviderUnavailableError("Pipedrive returned an invalid answer")
        return payload

    async def download(self, file_id: int) -> bytes:
        url = f"{self.origin}/api/v1/files/{file_id}/download"
        return await self._waiting(url, None, is_file=True)

    async def _waiting(self, url: str, params: Params | None, *, is_file: bool) -> bytes:
        """Waits out short burst limits: a page needs several calls."""
        attempts = 0
        while True:
            try:
                return await self._fetch(url, params, is_file=is_file)
            except ConnectorRateLimitError as exc:
                if attempts >= _RATE_RETRIES or exc.retry_after_seconds > _MAX_INLINE_WAIT:
                    raise
                attempts += 1
                await (self._sleep or asyncio.sleep)(exc.retry_after_seconds)

    async def _fetch(self, url: str, params: Params | None, *, is_file: bool) -> bytes:
        headers = self._headers
        limit = MAX_FILE_BYTES if is_file else MAX_RESPONSE_BYTES
        for _ in range(_MAX_REDIRECTS + 1):
            try:
                async with (
                    httpx.AsyncClient(
                        transport=self._transport, timeout=_TIMEOUT, follow_redirects=False
                    ) as client,
                    client.stream("GET", url, params=params, headers=headers) as response,
                ):
                    if response.status_code not in _REDIRECTS:
                        _raise_for_status(response)
                        return await _read(response, limit)
                    target = urljoin(url, response.headers.get("location", ""))
            except httpx.HTTPError as exc:
                raise ConnectorProviderUnavailableError("Pipedrive could not be reached") from exc
            # Only a file download may be sent elsewhere, and never with the token.
            if not is_file:
                raise ConnectorProviderUnavailableError("Pipedrive redirected an API call")
            url, params = _file_address(target), None
            if urlsplit(url).netloc != urlsplit(self.origin).netloc:
                headers = {}
        raise ConnectorContentError("Pipedrive file redirects too often")


def _file_address(target: str) -> str:
    try:
        return check_url_syntax(target, target="webhook", require_https=True)
    except EgressBlockedError:
        raise ConnectorContentError("Pipedrive file address is not allowed") from None


async def _read(response: httpx.Response, limit: int) -> bytes:
    content = bytearray()
    async for chunk in response.aiter_bytes():
        content.extend(chunk)
        if len(content) > limit:
            raise ConnectorContentError("Pipedrive answer is larger than the limit")
    return bytes(content)


def _raise_for_status(response: httpx.Response) -> None:
    status = response.status_code
    if status == 200:
        return
    if status == 401:
        raise ConnectorAuthError("Pipedrive rejected the token; connect again")
    if status == 403:
        raise ConnectorPermissionError(
            "Pipedrive refused access; check the app scopes and the connected person's rights"
        )
    if status in (404, 410):
        raise PipedriveNotFoundError("Pipedrive record is not there")
    if status == 429:
        wait = rate_limit_wait(response.headers)
        raise ConnectorRateLimitError("Pipedrive rate limit reached", retry_after_seconds=wait)
    if status == 400:
        raise ConnectorContentError("Pipedrive refused the request")
    raise ConnectorProviderUnavailableError(f"Pipedrive returned {status}")
