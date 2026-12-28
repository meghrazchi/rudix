"""Calls to the Airtable Web API: one fixed host, reads only, error mapping, size limits.

The token goes to the API only. Files are read without it, from the short-lived address Airtable
names. Airtable allows five calls a second per base and then refuses everything for 30 seconds,
so calls to one base keep a small distance.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from typing import Any
from urllib.parse import urlsplit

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

API_URL = "https://api.airtable.com/v0"
TIMEOUT_SECONDS = 60.0
MAX_ANSWER_BYTES = 50 * 1024 * 1024
SECONDS_BETWEEN_CALLS = 0.22
# "You will need to wait 30 seconds before subsequent requests will succeed."
LIMIT_SECONDS = 30
# The calls of the month are used up: nothing changes within minutes.
MONTHLY_LIMIT_SECONDS = 3600
_FILE_HOST = re.compile(r"(?:[a-z0-9-]+\.)*airtableusercontent\.com")
_MONTHLY_LIMIT = "PUBLIC_API_BILLING_LIMIT_EXCEEDED"
_EXPIRED = "LIST_RECORDS_ITERATOR_NOT_AVAILABLE"

Pace = ScopedMemory[float]


class AirtableRefusedError(ConnectorContentError):
    """Airtable did not accept the request, or does not know what it names."""


class AirtableMissingError(AirtableRefusedError):
    """HTTP 404."""


class AirtableTooLargeError(AirtableRefusedError):
    """One answer holds more than Rudix reads at once."""


class AirtableExpiredError(AirtableRefusedError):
    """The position in a listing works no longer; the listing has to start again."""


class AirtableClient:
    def __init__(
        self, http: httpx.AsyncClient, credential: Mapping[str, Any], pace: Pace, token: str
    ) -> None:
        self._http = http
        self._credential = dict(credential)
        self._pace = pace
        self._token = token

    async def get(
        self, path: str, query: Mapping[str, str] | None = None, *, base_id: str | None = None
    ) -> dict[str, Any]:
        return await self._ask("GET", path, base_id, params=dict(query or {}))

    async def list_records(
        self, base_id: str, table_id: str, wanted: Mapping[str, Any]
    ) -> dict[str, Any]:
        """The documented POST form of "list records", for tables with many fields. It reads."""
        path = f"{base_id}/{table_id}/listRecords"
        return await self._ask("POST", path, base_id, json=dict(wanted))

    async def _wait_for_turn(self, base_id: str) -> None:
        now = asyncio.get_running_loop().time()
        turn = max(now, self._pace.get(self._credential, base_id) or now)
        self._pace.put(self._credential, base_id, turn + SECONDS_BETWEEN_CALLS)
        if turn > now:
            await asyncio.sleep(turn - now)

    async def _ask(
        self, method: str, path: str, base_id: str | None, **parts: Any
    ) -> dict[str, Any]:
        if base_id is not None:
            await self._wait_for_turn(base_id)
        headers = {"Authorization": f"Bearer {self._token}", "Accept": "application/json"}
        body = bytearray()
        try:
            async with self._http.stream(
                method, f"{API_URL}/{path}", headers=headers, **parts
            ) as response:
                async for chunk in response.aiter_bytes():
                    body.extend(chunk)
                    if len(body) > MAX_ANSWER_BYTES:
                        raise AirtableTooLargeError("The answer of Airtable is too large.")
        except httpx.HTTPError as exc:
            raise ConnectorProviderUnavailableError("Airtable could not be reached.") from exc
        try:
            answer = read_json(body)
        except ValueError:
            answer = None
        _check(response, _code(answer))
        if not isinstance(answer, dict):
            raise ConnectorProviderUnavailableError("Airtable sent an unreadable answer.")
        return answer

    async def download(self, url: str, max_bytes: int) -> bytes | None:
        """The bytes of a file, or None when it is larger than ``max_bytes``."""
        if not is_file_url(url):
            raise ConnectorContentError("Airtable named an unexpected address for a file.")
        body = bytearray()
        try:
            async with self._http.stream("GET", url) as response:
                status = response.status_code
                if status == 429 or status >= 500:
                    raise ConnectorProviderUnavailableError("Airtable cannot send files now.")
                if status != 200:
                    raise ConnectorContentError("The Airtable file cannot be read.")
                async for chunk in response.aiter_bytes():
                    body.extend(chunk)
                    if len(body) > max_bytes:
                        return None
        except httpx.HTTPError as exc:
            raise ConnectorProviderUnavailableError("Airtable could not be reached.") from exc
        return bytes(body)


def is_file_url(url: str) -> bool:
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return False
    return (
        parts.scheme == "https"
        and port in (None, 443)
        and parts.username is None
        and _FILE_HOST.fullmatch(parts.hostname or "") is not None
    )


def _code(answer: Any) -> str:
    """``{"error": "CODE"}``, ``{"error": {"type": "CODE"}}``, or ``{"errors": [{"error": ..}]}``."""
    if not isinstance(answer, dict):
        return ""
    several = answer.get("errors")
    first = several[0] if isinstance(several, list) and several else answer
    error = first.get("error") if isinstance(first, dict) else None
    return str(error.get("type") if isinstance(error, dict) else error or "")


def _check(response: httpx.Response, code: str) -> None:
    status = response.status_code
    if status == 200:
        return
    if status == 429:
        if code == _MONTHLY_LIMIT:
            raise ConnectorRateLimitError(
                "The monthly API calls of the Airtable workspace are used up.",
                retry_after_seconds=MONTHLY_LIMIT_SECONDS,
            )
        raise ConnectorRateLimitError(
            "The call limit of the Airtable base is reached.",
            retry_after_seconds=parse_retry_after(response.headers, default_seconds=LIMIT_SECONDS),
        )
    if status == 401:
        raise ConnectorAuthError("Airtable refused the sign-in. Connect again.")
    if status == 403:
        raise ConnectorPermissionError(
            "Airtable denied access. Check that the base is still shared with this connection."
        )
    if status == 404:
        raise AirtableMissingError("Airtable does not have this any more.")
    if status >= 500 or status == 408 or status < 400:
        raise ConnectorProviderUnavailableError("Airtable is not available now.")
    if code == _EXPIRED:
        raise AirtableExpiredError("Airtable lost the position in a table.")
    raise AirtableRefusedError("Airtable did not accept the request.")


@asynccontextmanager
async def airtable_client(
    credential: Mapping[str, Any], pace: Pace, transport: httpx.AsyncBaseTransport | None = None
) -> AsyncIterator[AirtableClient]:
    token = str(credential.get("access_token") or "").strip()
    if not token:
        raise ConnectorAuthError("The Airtable sign-in is missing. Connect again.")
    async with httpx.AsyncClient(
        timeout=TIMEOUT_SECONDS, transport=transport, follow_redirects=False
    ) as http:
        yield AirtableClient(http, credential, pace, token)
