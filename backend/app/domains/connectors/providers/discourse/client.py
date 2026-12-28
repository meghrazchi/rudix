"""Read-only HTTP calls to one Discourse forum.

Every request is a GET. The host is the customer's own, so it is resolved and checked for each
client, and every request of that client goes to the checked address. The key is sent in the
``Api-Key`` header to that host only; redirects are never followed.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from typing import Any

import httpx

from app.core.egress_guard import EgressBlockedError, resolve_checked_target
from app.domains.connectors.providers.discourse.config import Account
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
USER_AGENT = "Rudix-Connector/1.0"

Params = Sequence[tuple[str, str | int]]


class DiscourseNotFoundError(ConnectorContentError):
    """The record does not exist, or this key may not know that it does."""


# A clear "not for you (any more)": what is behind it must not keep its readers.
CLOSED = (ConnectorPermissionError, DiscourseNotFoundError)


def _wait_seconds(headers: httpx.Headers, body: bytes) -> int:
    if headers.get("retry-after"):
        return parse_retry_after(headers)
    try:
        seconds = read_json(body)["extras"]["wait_seconds"]
        return max(1, int(seconds))
    except (ValueError, TypeError, KeyError, OverflowError):
        return 60


def _check(status: int) -> None:
    if status == 401:
        raise ConnectorAuthError("Discourse rejected the API key. Connect again with a new key.")
    if status == 403:
        raise ConnectorPermissionError("Discourse denied access to this API key.")
    if status in (404, 410):
        raise DiscourseNotFoundError("The Discourse record was not found.")
    if 300 <= status < 500 and status not in (408, 425):
        # About this one request: asking again gives the same answer.
        raise ConnectorContentError(f"Discourse refused the request with status {status}")
    if status != 200:
        raise ConnectorProviderUnavailableError(f"Discourse returned status {status}")


class DiscourseClient:
    def __init__(self, http: httpx.AsyncClient, account: Account, pin: dict[str, str]) -> None:
        self._http = http
        self._account = account
        self._pin = pin
        self.requests = 0

    async def get(
        self, path: str, params: Params = (), *, anonymous: bool = False
    ) -> dict[str, Any]:
        """One JSON object. ``anonymous``: without the key, as any visitor would ask."""
        data = await self._read(path, params, anonymous=anonymous)
        if not isinstance(data, dict):
            raise ConnectorProviderUnavailableError("The Discourse answer is not an object.")
        return data

    async def array(self, path: str, params: Params = ()) -> list[Any]:
        """A list the forum answers as a bare array."""
        data = await self._read(path, params)
        if not isinstance(data, list):
            raise ConnectorProviderUnavailableError("The Discourse answer is not a list.")
        return data

    async def _read(self, path: str, params: Params, *, anonymous: bool = False) -> Any:
        self.requests += 1
        # A cookie from an earlier answer must not turn a visitor's request into a signed one.
        self._http.cookies.clear()
        headers = (
            {}
            if anonymous
            else {"Api-Key": self._account.api_key, "Api-Username": self._account.username}
        )
        body = bytearray()
        try:
            async with self._http.stream(
                "GET",
                f"{self._account.path}{path}",
                params=list(params),
                headers=headers,
                extensions=dict(self._pin),
            ) as response:
                status = response.status_code
                if status != 429:
                    _check(status)
                async for chunk in response.aiter_bytes():
                    body.extend(chunk)
                    if len(body) > MAX_RESPONSE_BYTES:
                        raise ConnectorContentError("The Discourse answer is too large.")
        except httpx.HTTPError as exc:
            raise ConnectorProviderUnavailableError("The Discourse request failed.") from exc
        if status == 429:
            raise ConnectorRateLimitError(
                "Discourse asks to wait before the next request.",
                retry_after_seconds=_wait_seconds(response.headers, bytes(body)),
            )
        try:
            return read_json(body)
        except ValueError as exc:
            raise ConnectorProviderUnavailableError("The Discourse answer is not JSON.") from exc

    async def require_admin(self) -> None:
        """A wrong key and a user without the rights must end the run before anything else."""
        try:
            data = await self.get("/session/current.json")
        except (ConnectorPermissionError, ConnectorContentError) as exc:
            raise ConnectorAuthError(
                "Discourse rejected the API key. Check the address, the key and the username, "
                "or connect again with a new key."
            ) from exc
        user = data.get("current_user")
        if not isinstance(user, dict) or user.get("admin") is not True:
            raise ConnectorPermissionError(
                "The API user is not an administrator. Make the key for an administrator."
            )


async def _pinned(account: Account) -> tuple[str, dict[str, str]]:
    try:
        target = await resolve_checked_target(
            f"https://{account.host}/", target="webhook", require_https=True
        )
    except EgressBlockedError as exc:
        if exc.reason == "resolution":
            raise ConnectorProviderUnavailableError(
                "The address of the forum could not be resolved."
            ) from exc
        raise ConnectorPermissionError("The address of the forum must be a public host.") from exc
    literal = f"[{target.address}]" if ":" in target.address else target.address
    return f"https://{literal}", {"sni_hostname": account.host}


@asynccontextmanager
async def discourse_client(
    account: Account, transport: httpx.AsyncBaseTransport | None = None
) -> AsyncIterator[DiscourseClient]:
    base, pin = await _pinned(account)
    async with httpx.AsyncClient(
        base_url=base,
        headers={"Host": account.host, "Accept": "application/json", "User-Agent": USER_AGENT},
        timeout=TIMEOUT_SECONDS,
        transport=transport,
        follow_redirects=False,
        # A proxy from the environment would undo the checked address.
        trust_env=False,
    ) as http:
        yield DiscourseClient(http, account, pin)
