"""HTTP calls to the fixed HubSpot API host, with error mapping and size limits."""

from __future__ import annotations

import asyncio
import math
from collections.abc import Awaitable, Callable
from typing import Any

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

API_BASE = "https://api.hubapi.com"
VERSION = "2026-09"
MAX_RESPONSE_BYTES = 20 * 1024 * 1024
_TIMEOUT = 30.0
# The daily limit resets at midnight of the account's time zone, which the answer does not name.
DAILY_RETRY_SECONDS = 3600
_MAX_INLINE_WAIT = 10


def rate_limit_wait(headers: httpx.Headers, payload: dict[str, Any]) -> int:
    if str(payload.get("policyName") or "").upper() == "DAILY":
        return DAILY_RETRY_SECONDS
    interval = headers.get("X-HubSpot-RateLimit-Interval-Milliseconds", "")
    # Search answers carry no rate limit headers; its window is one second.
    default = max(1, math.ceil(int(interval) / 1000)) if interval.isdigit() else 1
    return parse_retry_after(headers, default_seconds=default)


class HubSpotClient:
    """One client per adapter call. ``rate_limit_retries`` waits out short limits itself."""

    def __init__(
        self,
        token: str,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        rate_limit_retries: int = 0,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
        self._transport = transport
        self._retries = rate_limit_retries
        self._sleep = sleep

    async def get(self, path: str, params: dict[str, str] | None = None) -> dict[str, Any]:
        return await self._request("GET", path, params=params)

    async def post(self, path: str, body: dict[str, Any]) -> dict[str, Any]:
        return await self._request("POST", path, body=body)

    async def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, str] | None = None,
        body: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        attempts = 0
        while True:
            try:
                return await self._once(method, path, params=params, body=body)
            except ConnectorRateLimitError as exc:
                if attempts >= self._retries or exc.retry_after_seconds > _MAX_INLINE_WAIT:
                    raise
                attempts += 1
                await self._sleep(exc.retry_after_seconds)

    async def _once(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, str] | None,
        body: dict[str, Any] | None,
    ) -> dict[str, Any]:
        try:
            async with httpx.AsyncClient(
                transport=self._transport, timeout=_TIMEOUT, follow_redirects=False
            ) as client:
                async with client.stream(
                    method, f"{API_BASE}{path}", params=params, json=body, headers=self._headers
                ) as response:
                    content = bytearray()
                    async for chunk in response.aiter_bytes():
                        content.extend(chunk)
                        if len(content) > MAX_RESPONSE_BYTES:
                            raise ConnectorContentError("HubSpot answer is larger than the limit")
        except httpx.HTTPError as exc:
            raise ConnectorProviderUnavailableError("HubSpot could not be reached") from exc
        try:
            payload = read_json(content)
        except ValueError:
            payload = None
        _raise_for_status(response, payload if isinstance(payload, dict) else {})
        if not isinstance(payload, dict):
            raise ConnectorProviderUnavailableError("HubSpot returned an invalid answer")
        return payload


def _raise_for_status(response: httpx.Response, payload: dict[str, Any]) -> None:
    status = response.status_code
    if status in (200, 207):
        return
    if status == 401:
        raise ConnectorAuthError("HubSpot rejected the token")
    if status == 403:
        raise ConnectorPermissionError("HubSpot refused access; check the granted scopes")
    if status == 429:
        wait = rate_limit_wait(response.headers, payload)
        raise ConnectorRateLimitError("HubSpot rate limit reached", retry_after_seconds=wait)
    if status in (400, 404):
        raise ConnectorContentError(f"HubSpot refused the request ({status})")
    raise ConnectorProviderUnavailableError(f"HubSpot returned {status}")
