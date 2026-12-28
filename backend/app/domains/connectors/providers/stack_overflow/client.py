"""Read-only HTTP calls to one team of Stack Overflow Internal (API v3).

Every request is a GET with the token in the ``Authorization`` header, to one host. Redirects
are never followed and no address from an answer is requested. A host on the customer's own
domain is resolved and checked first, and the connection goes to the checked address.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any

import httpx

from app.core.egress_guard import EgressBlockedError, resolve_checked_target
from app.domains.connectors.providers.stack_overflow.config import Account
from app.domains.connectors.sdk.json_text import read_json
from app.domains.connectors.sdk.rate_limits import parse_retry_after
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
    ConnectorRateLimitError,
)

TIMEOUT_SECONDS = 30.0
MAX_RESPONSE_BYTES = 20 * 1024 * 1024
MAX_PAUSE_SECONDS = 3.0
# The only values the API takes are 15, 30, 50 and 100.
PAGE_SIZE = 100
USER_AGENT = "Rudix-Connector/1.0"
# The three documented limits: header with the calls left, header with the wait.
_LIMITS = (
    ("x-burst-throttle-calls-left", "x-burst-throttle-seconds-until-full"),
    ("x-token-bucket-calls-left", "x-token-bucket-seconds-until-next-refill"),
    ("x-rate-limit-calls-left", "x-rate-limit-seconds-until-reset"),
)


class StackNotFoundError(ConnectorContentError):
    """The record does not exist, or this token may not know that it does."""


@dataclass(frozen=True)
class Page:
    rows: list[dict[str, Any]]
    more: bool


def _number(value: str | None) -> int | None:
    return int(value) if value and value.isdecimal() else None


def _wait_seconds(headers: httpx.Headers) -> int:
    waits = [
        seconds
        for left, wait in _LIMITS
        if _number(headers.get(left)) == 0 and (seconds := _number(headers.get(wait))) is not None
    ]
    return max(1, max(waits)) if waits else parse_retry_after(headers)


def _check(status: int, headers: httpx.Headers) -> None:
    if status == 429:
        seconds = _wait_seconds(headers)
        raise ConnectorRateLimitError(
            "Stack Overflow asks to wait before the next request.", retry_after_seconds=seconds
        )
    if status == 401:
        raise ConnectorAuthError(
            "Stack Overflow rejected the access token. Connect again with a new token."
        )
    if status == 403:
        raise ConnectorPermissionError("Stack Overflow denied access to this token.")
    if status == 404:
        raise StackNotFoundError("The Stack Overflow record was not found.")
    if 400 <= status < 500 and status not in (408, 425):
        # About this one request: asking again gives the same answer.
        raise ConnectorContentError(f"Stack Overflow refused the request with status {status}")
    if status != 200:
        raise ConnectorProviderUnavailableError(f"Stack Overflow returned status {status}")


def _rows(data: object) -> list[dict[str, Any]]:
    if not isinstance(data, list) or not all(
        isinstance(row, dict) and type(row.get("id")) is int for row in data
    ):
        # Leaving a broken row out would look like a removed item.
        raise ConnectorProviderUnavailableError("The Stack Overflow answer is not a list.")
    return data


class StackClient:
    def __init__(self, http: httpx.AsyncClient, path: str, extensions: Mapping[str, str]) -> None:
        self._http = http
        self._path = path
        self._extensions = dict(extensions)
        self.requests = 0

    async def _get(self, path: str, params: Mapping[str, str | int] | None = None) -> Any:
        self.requests += 1
        body = bytearray()
        try:
            async with self._http.stream(
                "GET", f"{self._path}{path}", params=params, extensions=self._extensions
            ) as response:
                _check(response.status_code, response.headers)
                headers = response.headers
                async for chunk in response.aiter_bytes():
                    body.extend(chunk)
                    if len(body) > MAX_RESPONSE_BYTES:
                        raise ConnectorContentError("The Stack Overflow answer is too large.")
        except httpx.HTTPError as exc:
            raise ConnectorProviderUnavailableError("The Stack Overflow request failed.") from exc
        # The next request of a burst would be refused; a short wait avoids that.
        if _number(headers.get("x-burst-throttle-calls-left")) == 0:
            full = _number(headers.get("x-burst-throttle-seconds-until-full")) or 1
            await asyncio.sleep(min(float(full), MAX_PAUSE_SECONDS))
        try:
            return read_json(body)
        except ValueError as exc:
            raise ConnectorProviderUnavailableError(
                "The Stack Overflow answer is not JSON."
            ) from exc

    async def record(self, path: str) -> dict[str, Any]:
        data = await self._get(path)
        if not isinstance(data, dict) or type(data.get("id")) is not int:
            raise ConnectorProviderUnavailableError("The Stack Overflow answer is not a record.")
        return data

    async def array(self, path: str) -> list[dict[str, Any]]:
        """A list the API gives in one piece, such as comments."""
        return _rows(await self._get(path))

    async def page(self, path: str, number: int, **params: str) -> Page:
        query: dict[str, str | int] = {**params, "page": number, "pageSize": PAGE_SIZE}
        data = await self._get(path, query)
        total = data.get("totalPages") if isinstance(data, dict) else None
        if type(total) is not int:
            raise ConnectorProviderUnavailableError("The Stack Overflow answer is not a page.")
        return Page(_rows(data.get("items")), number < total)


async def _pinned(account: Account) -> tuple[str, dict[str, str], dict[str, str]]:
    """Base address, headers and request extensions for a domain the customer owns."""
    try:
        target = await resolve_checked_target(
            f"https://{account.api_host}/", target="webhook", require_https=True
        )
    except EgressBlockedError as exc:
        if exc.reason == "resolution":
            raise ConnectorProviderUnavailableError(
                "The address of the Stack Overflow site could not be resolved."
            ) from exc
        raise ConnectorPermissionError("The address of the site must be a public host.") from exc
    literal = f"[{target.address}]" if ":" in target.address else target.address
    return f"https://{literal}", {"Host": account.api_host}, {"sni_hostname": account.api_host}


@asynccontextmanager
async def stack_client(
    account: Account, transport: httpx.AsyncBaseTransport | None = None
) -> AsyncIterator[StackClient]:
    base = f"https://{account.api_host}"
    headers: dict[str, str] = {}
    extensions: dict[str, str] = {}
    if account.custom_host:
        base, headers, extensions = await _pinned(account)
    async with httpx.AsyncClient(
        base_url=base,
        headers={
            **headers,
            "Authorization": f"Bearer {account.token}",
            "Accept": "application/json",
            "User-Agent": USER_AGENT,
        },
        timeout=TIMEOUT_SECONDS,
        transport=transport,
        follow_redirects=False,
        # A proxy from the environment would undo the checked address.
        trust_env=not account.custom_host,
    ) as http:
        yield StackClient(http, account.api_path, extensions)
