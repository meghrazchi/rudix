"""Read-only HTTP calls to DocuSign: error mapping, size limits, and the hourly call limit.

Only GET is sent. The token goes to ``account.docusign.com`` and to the account's own API host,
which must be one label under ``docusign.net``. Redirects and links from answers are not followed.
"""

from __future__ import annotations

import hashlib
import math
import re
import time
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from typing import Any

import httpx

from app.domains.connectors.providers.docusign.registration import AUTH_BASE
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

TIMEOUT_SECONDS = 30.0
MAX_JSON_BYTES = 20 * 1024 * 1024
MAX_DOCUMENT_BYTES = 50 * 1024 * 1024
HOUR = 3600
BURST_SECONDS = 30
# Part of the hourly calls left to the customer's other DocuSign apps, which share the limit.
RESERVED_SHARE = 0.05

_API_BASE = re.compile(r"https://[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.docusign\.net")

Params = Mapping[str, str | int]


class DocuSignNotFoundError(ConnectorContentError):
    """The envelope or document does not exist (any more)."""


class DocuSignRequestError(ConnectorContentError):
    """DocuSign refused this one request."""


class _TooLargeError(Exception):
    pass


def checked_api_base(value: object) -> str:
    """The account's API address, only when it is a plain https host of DocuSign."""
    text = value.lower().removesuffix("/") if isinstance(value, str) else ""
    if _API_BASE.fullmatch(text) is None:
        raise ConnectorPermissionError("DocuSign named an API address that is not its own.")
    return text


def _seconds_to_reset(headers: httpx.Headers) -> int:
    """Until the hourly count starts again: the named time, else the top of the hour."""
    now = time.time()
    raw = headers.get("X-RateLimit-Reset", "")
    if raw.isdecimal() and 0 < int(raw) - now <= HOUR:
        return math.ceil(int(raw) - now)
    return math.ceil(HOUR - now % HOUR)


def _error_code(body: bytes) -> str:
    try:
        data = read_json(body)
    except ValueError:
        return ""
    if not isinstance(data, dict):
        return ""
    return str(data.get("errorCode") or data.get("error") or "").upper()


def _raise_for_status(status: int, headers: httpx.Headers, body: bytes) -> None:
    code = _error_code(body)
    # Production answered limits with 400 until the rollout of 2026.
    limited = "INVOCATION_LIMIT_EXCEEDED" in code or "POLLING_LIMIT_EXCEEDED" in code
    # 444: blocked by DocuSign's traffic management because of too many calls.
    if limited or status in (429, 444):
        wait = BURST_SECONDS if code.startswith("BURST_") else _seconds_to_reset(headers)
        raise ConnectorRateLimitError(
            "DocuSign call limit reached",
            retry_after_seconds=parse_retry_after(headers, default_seconds=wait),
        )
    if status == 401:
        raise ConnectorAuthError("DocuSign rejected the sign-in; connect again")
    if status == 403:
        raise ConnectorPermissionError("DocuSign denied access")
    if status == 404:
        raise DocuSignNotFoundError("DocuSign record not found")
    if status == 408 or status >= 500 or 200 <= status < 400:
        raise ConnectorProviderUnavailableError(f"DocuSign answered with status {status}")
    raise DocuSignRequestError(f"DocuSign rejected the request ({status})")


class DocuSignClient:
    def __init__(
        self, http: httpx.AsyncClient, credential: dict[str, Any], pauses: ScopedMemory[float]
    ) -> None:
        self._http = http
        self._credential = credential
        self._pauses = pauses

    async def user_info(self) -> dict[str, Any]:
        return await self.get_json(f"{AUTH_BASE}/oauth/userinfo")

    async def get_json(self, url: str, params: Params | None = None) -> dict[str, Any]:
        try:
            _, body = await self._get(url, params, MAX_JSON_BYTES, "application/json")
        except _TooLargeError as exc:
            raise ConnectorProviderUnavailableError("DocuSign answer is too large") from exc
        try:
            data = read_json(body)
        except ValueError as exc:
            raise ConnectorProviderUnavailableError("DocuSign answer is not JSON") from exc
        if not isinstance(data, dict):
            raise ConnectorProviderUnavailableError("DocuSign answer is not an object")
        return data

    async def get_pdf(self, url: str) -> bytes | None:
        """The document, or None when it is larger than the limit."""
        try:
            kind, body = await self._get(url, None, MAX_DOCUMENT_BYTES, "application/pdf")
        except _TooLargeError:
            return None
        if kind.startswith("text/html"):
            raise ConnectorProviderUnavailableError("DocuSign sent a web page, not a document")
        if b"%PDF-" not in body[:1024]:
            raise ConnectorContentError("DocuSign document is not a PDF")
        return body

    async def _get(
        self, url: str, params: Params | None, limit: int, accept: str
    ) -> tuple[str, bytes]:
        self._check_pause()
        body = bytearray()
        try:
            async with self._http.stream(
                "GET", url, params=params, headers={"Accept": accept}
            ) as response:
                async for chunk in response.aiter_bytes():
                    body.extend(chunk)
                    if len(body) > limit:
                        raise _TooLargeError
        except httpx.HTTPError as exc:
            raise ConnectorProviderUnavailableError("DocuSign is unreachable") from exc
        if response.status_code != 200:
            _raise_for_status(response.status_code, response.headers, bytes(body))
        self._note_usage(response.headers)
        return response.headers.get("Content-Type", "").lower(), bytes(body)

    def _check_pause(self) -> None:
        until = self._pauses.get(self._credential, "until")
        if until is not None and (left := math.ceil(until - time.time())) > 0:
            raise ConnectorRateLimitError(
                "DocuSign hourly calls are nearly used up", retry_after_seconds=left
            )

    def _note_usage(self, headers: httpx.Headers) -> None:
        """Stop before the limit is reached: it also blocks the customer's other apps."""
        limit = headers.get("X-RateLimit-Limit", "")
        remaining = headers.get("X-RateLimit-Remaining", "")
        if not (limit.isdecimal() and remaining.isdecimal()):
            return
        if int(remaining) < int(limit) * RESERVED_SHARE:
            until = time.time() + _seconds_to_reset(headers)
            self._pauses.put(self._credential, "until", until)


def token_mark(credential: Mapping[str, Any]) -> str:
    """Tells one sign-in from the next without keeping the token."""
    return hashlib.sha256(str(credential.get("access_token")).encode()).hexdigest()


@asynccontextmanager
async def docusign_client(
    credential: dict[str, Any],
    pauses: ScopedMemory[float],
    transport: httpx.AsyncBaseTransport | None = None,
) -> AsyncIterator[DocuSignClient]:
    token = str(credential.get("access_token") or "").strip()
    if not token:
        raise ConnectorAuthError("DocuSign credential has no access token; connect again")
    async with httpx.AsyncClient(
        timeout=TIMEOUT_SECONDS,
        headers={"Authorization": f"Bearer {token}"},
        transport=transport,
        follow_redirects=False,
    ) as http:
        yield DocuSignClient(http, credential, pauses)
