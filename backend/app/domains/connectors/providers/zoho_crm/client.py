"""Read-only calls to the Zoho CRM API of one data center, with error mapping and limits."""

from __future__ import annotations

import asyncio
import math
from collections.abc import Awaitable, Callable, Mapping
from decimal import Decimal
from typing import Any

import httpx

from app.domains.connectors.sdk.json_text import read_json
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
    ConnectorRateLimitError,
)

API = "/crm/v8"
MAX_RESPONSE_BYTES = 40 * 1024 * 1024
_MAX_ERROR_BYTES = 64 * 1024
_TIMEOUT = 30.0
# Credits count for the last 24 hours, so some come back every hour.
DAILY_RETRY_SECONDS = 3600
# Too many calls at once, by all the tools of the customer together.
BUSY_RETRY_SECONDS = 5
# The last credits of the day are left to the customer's other tools.
CREDIT_RESERVE = 500
_MAX_INLINE_WAIT = 10
_RATE_RETRIES = 3

Params = Mapping[str, str | int]


class ZohoRequestError(ConnectorContentError):
    """Zoho refused this one request; ``code`` is Zoho's name for the reason."""

    def __init__(self, message: str, code: str = "") -> None:
        super().__init__(message)
        self.code = code


class ZohoNotFoundError(ZohoRequestError):
    """What was asked for does not exist (any more)."""


class ZohoTooLargeError(ConnectorContentError):
    """The answer is over the size limit; ask for less at once."""


class ZohoClient:
    """One client per adapter call; the token goes to ``origin`` only."""

    def __init__(
        self,
        origin: str,
        token: str,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        sleep: Callable[[float], Awaitable[None]] | None = None,
    ) -> None:
        self._origin = origin
        self._headers = {"Authorization": f"Zoho-oauthtoken {token}", "Accept": "application/json"}
        self._transport = transport
        self._sleep = sleep
        self._used_up = False

    async def get(
        self, path: str, params: Params | None = None, *, since: str | None = None
    ) -> dict[str, Any] | None:
        """The answer, or None when Zoho has nothing for this request (204, 304)."""
        if self._used_up:
            raise _credits_used()
        headers = {**self._headers, "If-Modified-Since": since} if since else self._headers
        attempts = 0
        while True:
            try:
                return await self._fetch(f"{self._origin}{API}{path}", params, headers)
            except ConnectorRateLimitError as exc:
                if attempts >= _RATE_RETRIES or exc.retry_after_seconds > _MAX_INLINE_WAIT:
                    raise
                attempts += 1
                await (self._sleep or asyncio.sleep)(exc.retry_after_seconds)

    async def _fetch(
        self, url: str, params: Params | None, headers: dict[str, str]
    ) -> dict[str, Any] | None:
        try:
            async with (
                httpx.AsyncClient(
                    transport=self._transport, timeout=_TIMEOUT, follow_redirects=False
                ) as client,
                client.stream("GET", url, params=params, headers=headers) as response,
            ):
                status = response.status_code
                left = _credits_left(response.headers)
                if status in (204, 304):
                    content = b""
                else:
                    limit = MAX_RESPONSE_BYTES if status == 200 else _MAX_ERROR_BYTES
                    content = await _read(response, limit)
        except httpx.HTTPError as exc:
            raise ConnectorProviderUnavailableError("Zoho CRM could not be reached") from exc
        if status not in (200, 204, 304):
            raise _error(status, _code(content), response.headers)
        self._used_up = left is not None and left < CREDIT_RESERVE
        if status != 200:
            return None
        payload = _parsed(content)
        if payload is None:
            raise ConnectorProviderUnavailableError("Zoho CRM returned an invalid answer")
        return payload


async def _read(response: httpx.Response, limit: int) -> bytes:
    content = bytearray()
    async for chunk in response.aiter_bytes():
        content.extend(chunk)
        if len(content) > limit:
            if response.status_code != 200:
                return b""  # the status says enough
            raise ZohoTooLargeError("Zoho CRM answer is larger than the limit")
    return bytes(content)


def _parsed(content: bytes) -> dict[str, Any] | None:
    try:
        # Amounts keep every digit.
        payload = read_json(content, parse_float=Decimal)
    except ValueError:
        return None
    return payload if isinstance(payload, dict) else None


def _code(content: bytes) -> str:
    code = (_parsed(content) or {}).get("code")
    return code if isinstance(code, str) else ""


def _credits_left(headers: httpx.Headers) -> int | None:
    """Zoho sends this once half of the daily credits is used."""
    value = headers.get("x-api-credits-remaining", "").strip()
    return int(value) if value.isascii() and value.isdigit() else None


def _credits_used() -> ConnectorRateLimitError:
    return ConnectorRateLimitError(
        "The daily Zoho CRM API credits are almost used up",
        retry_after_seconds=DAILY_RETRY_SECONDS,
    )


def _wait(code: str, headers: httpx.Headers) -> int:
    left = _credits_left(headers)
    if left is not None and left < CREDIT_RESERVE:
        return DAILY_RETRY_SECONDS
    try:
        return max(1, math.ceil(float(headers.get("retry-after", ""))))
    except (ValueError, OverflowError):
        return BUSY_RETRY_SECONDS if code == "TOO_MANY_REQUESTS" else DAILY_RETRY_SECONDS


def _error(status: int, code: str, headers: httpx.Headers) -> Exception:
    if status == 401:
        if code == "OAUTH_SCOPE_MISMATCH":
            return ConnectorAuthError("Zoho CRM sign-in lacks a permission; connect again")
        return ConnectorAuthError("Zoho CRM rejected the token; connect again")
    if status == 429:
        return ConnectorRateLimitError(
            "Zoho CRM rate limit reached", retry_after_seconds=_wait(code, headers)
        )
    if status == 403 or code in ("NO_PERMISSION", "AUTHORIZATION_FAILED"):
        return ConnectorPermissionError(
            "Zoho CRM refused access; sign in as an administrator with API access"
        )
    if status in (404, 410):
        return ZohoNotFoundError("Zoho CRM does not have what was asked for", code)
    if status in (400, 422):
        return ZohoRequestError("Zoho CRM refused the request", code)
    return ConnectorProviderUnavailableError(f"Zoho CRM returned {status}")
