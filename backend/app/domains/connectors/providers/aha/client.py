"""Read-only HTTP calls to one Aha! account.

Every request is a GET to ``https://<subdomain>.aha.io/api/v1``. No address from an answer is
followed, and neither are redirects, so the token cannot leave that host.
"""

from __future__ import annotations

import asyncio
import math
import time
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from typing import Any

import httpx

from app.core.config import settings
from app.core.egress_guard import check_url_syntax
from app.domains.connectors.providers.aha.config import Account
from app.domains.connectors.sdk.json_text import read_json
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
    ConnectorRateLimitError,
)

TIMEOUT_SECONDS = 30.0
MAX_RESPONSE_BYTES = 10 * 1024 * 1024
# A wait this short is slept out; a longer one belongs to the engine.
SHORT_WAIT_SECONDS = 5
SHORT_WAITS = 2
MAX_WAIT_SECONDS = 3600
# What concerns one record or one list, not the whole account.
REFUSED = (ConnectorContentError, ConnectorPermissionError)


def _user_agent() -> str:
    """Aha! asks for a way to reach whoever runs the app: the address of this installation."""
    return f"Rudix-Connector/1.0 ({str(settings.frontend_base_url).rstrip('/')})"


class AhaNotFoundError(ConnectorContentError):
    """The record does not exist (any more)."""


class AhaTooLargeError(ConnectorContentError):
    """The answer is over the size limit; a smaller page may do."""


def _wait_seconds(headers: httpx.Headers) -> int:
    """``X-Ratelimit-Reset`` is the Unix time from which calls work again."""
    try:
        wait = math.ceil(float(headers.get("X-Ratelimit-Reset", "")) - time.time())
    except (ValueError, OverflowError):
        return 60
    return max(1, min(wait, MAX_WAIT_SECONDS))


def _check(status: int) -> None:
    if status == 200:
        return
    if status == 401:
        raise ConnectorAuthError("Aha! rejected the sign-in. Connect again.")
    if status == 403:
        raise ConnectorPermissionError("Aha! denied access. Check what the account may see.")
    if status == 404:
        raise AhaNotFoundError("The Aha! record was not found.")
    if status in (400, 410, 422):
        raise ConnectorContentError(f"Aha! refused a request with status {status}.")
    raise ConnectorProviderUnavailableError(f"Aha! returned status {status}.")


class AhaClient:
    def __init__(self, http: httpx.AsyncClient) -> None:
        self._http = http
        # Requests made, to bound the work of one sync page.
        self.requests = 0

    async def _send(self, path: str, params: Mapping[str, int] | None) -> bytes | int:
        """The body, or the seconds to wait."""
        self.requests += 1
        body = bytearray()
        try:
            async with self._http.stream("GET", f"/api/v1{path}", params=params) as response:
                if response.status_code == 429:
                    return _wait_seconds(response.headers)
                _check(response.status_code)
                async for chunk in response.aiter_bytes():
                    body.extend(chunk)
                    if len(body) > MAX_RESPONSE_BYTES:
                        raise AhaTooLargeError("The Aha! answer is too large.")
        except httpx.HTTPError as exc:
            raise ConnectorProviderUnavailableError("The Aha! request failed.") from exc
        return bytes(body)

    async def get(self, path: str, params: Mapping[str, int] | None = None) -> dict[str, Any]:
        waited = 0
        while not isinstance(answer := await self._send(path, params), bytes):
            if answer > SHORT_WAIT_SECONDS or waited == SHORT_WAITS:
                raise ConnectorRateLimitError(
                    "Aha! asks to wait before more requests.", retry_after_seconds=answer
                )
            waited += 1
            await asyncio.sleep(answer)
        try:
            data = read_json(answer)
        except ValueError as exc:
            raise ConnectorProviderUnavailableError("The Aha! answer is not JSON.") from exc
        if not isinstance(data, dict):
            raise ConnectorProviderUnavailableError("The Aha! answer is not an object.")
        return data

    async def record(self, path: str, key: str) -> dict[str, Any]:
        found = (await self.get(path)).get(key)
        if not isinstance(found, dict):
            raise ConnectorContentError("The Aha! answer holds no record.")
        return found

    async def page(
        self, path: str, key: str, page: int, per_page: int
    ) -> tuple[list[dict[str, Any]], bool]:
        """One page of a list, and whether another one follows."""
        data = await self.get(path, {"page": page, "per_page": per_page})
        rows, pagination = data.get(key), data.get("pagination")
        said: dict[str, Any] = pagination if isinstance(pagination, dict) else {}
        total = said.get("total_pages")
        # A list read in part would look like removed records.
        if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
            raise ConnectorProviderUnavailableError("The Aha! answer is not a list.")
        if type(total) is not int or said.get("current_page", page) != page:
            raise ConnectorProviderUnavailableError("The Aha! list does not say its pages.")
        return rows, page < total


@asynccontextmanager
async def aha_client(
    account: Account, transport: httpx.AsyncBaseTransport | None = None
) -> AsyncIterator[AhaClient]:
    # The host is one checked label in front of a fixed domain.
    base_url = check_url_syntax(account.site, target="webhook", require_https=True)
    async with httpx.AsyncClient(
        base_url=base_url,
        headers={
            "Authorization": f"Bearer {account.token}",
            "Accept": "application/json",
            "User-Agent": _user_agent(),
        },
        timeout=TIMEOUT_SECONDS,
        transport=transport,
        follow_redirects=False,
    ) as http:
        yield AhaClient(http)
