"""Calls to the monday.com API: one fixed address, fixed queries, error mapping, size limits.

The API is GraphQL over POST and answers many refusals with HTTP 200 and an ``errors`` list. The
token goes to the API only. Files are read from the short-lived address monday.com names, without
the token.
"""

from __future__ import annotations

import re
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlsplit

import httpx

from app.domains.connectors.providers.monday.queries import API_VERSION, Query
from app.domains.connectors.sdk.json_text import read_json
from app.domains.connectors.sdk.rate_limits import parse_retry_after
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
    ConnectorRateLimitError,
)

API_URL = "https://api.monday.com/v2"
# A version works for at least six months after the next one; see docs/connectors/monday.md.
TIMEOUT_SECONDS = 60.0
MAX_ANSWER_BYTES = 30 * 1024 * 1024
# Where ``public_url`` of a file points to: monday.com itself or its storage at Amazon.
_FILE_HOST = re.compile(r"(?:[a-z0-9-]+\.)+(?:monday\.com|amazonaws\.com)")

_LIMITS = frozenset(
    {
        "complexitybudgetexhausted",
        "concurrencylimitexceeded",
        "dailylimitexceeded",
        "ipratelimitexceeded",
        "maxconcurrencyexceeded",
        "minutelimitrateexceeded",
        "ratelimitexceeded",
    }
)
_SIGN_IN = frozenset({"unauthenticated", "unauthorized"})
_DENIED = frozenset({"useraccessdenied", "userunauthorizedexception", "missingrequiredpermissions"})
_TOO_HEAVY = frozenset({"requestmaxcomplexityexceeded", "maxcomplexityexceeded"})
_OUTAGES = frozenset({"apitemporarilyblocked", "internalservererror"})
_CLEAR_STATUS = frozenset({401, 403, 423, 429, 500, 502, 503, 504})
# The answer lacks a picture or a file, nothing else.
_HARMLESS = frozenset({"assetunavailable"})


class MondayRefusedError(ConnectorContentError):
    """monday.com did not accept the request, for example an expired paging cursor."""


class MondayTooHeavyError(ConnectorContentError):
    """One request asked for more than monday.com answers at once."""


class MondayClient:
    def __init__(self, http: httpx.AsyncClient, token: str) -> None:
        self._http = http
        self._token = token

    async def ask(self, query: Query, **variables: Any) -> dict[str, Any]:
        """The ``data`` of the answer; every error of monday.com is raised."""
        headers = {
            "Authorization": f"Bearer {self._token}",
            "API-Version": API_VERSION,
            "Accept": "application/json",
        }
        body = bytearray()
        try:
            async with self._http.stream(
                "POST", API_URL, headers=headers, json={"query": query.text, "variables": variables}
            ) as response:
                async for chunk in response.aiter_bytes():
                    body.extend(chunk)
                    if len(body) > MAX_ANSWER_BYTES:
                        raise MondayTooHeavyError("The answer of monday.com is too large.")
        except httpx.HTTPError as exc:
            raise ConnectorProviderUnavailableError("monday.com could not be reached.") from exc
        try:
            answer = read_json(body)
        except ValueError:
            answer = None
        _check(response, answer if isinstance(answer, dict) else {})
        data = answer.get("data") if isinstance(answer, dict) else None
        if not isinstance(data, dict):
            raise ConnectorProviderUnavailableError("monday.com sent an unreadable answer.")
        return data

    async def download(self, url: str, max_bytes: int) -> bytes | None:
        """The bytes of a file, or None when it is larger than ``max_bytes``."""
        if not is_file_url(url):
            raise ConnectorContentError("monday.com named an unexpected address for a file.")
        body = bytearray()
        try:
            async with self._http.stream("GET", url) as response:
                status = response.status_code
                if status == 429 or status >= 500:
                    raise ConnectorProviderUnavailableError("monday.com cannot send files now.")
                if status != 200:
                    raise ConnectorContentError("The monday.com file cannot be read.")
                async for chunk in response.aiter_bytes():
                    body.extend(chunk)
                    if len(body) > max_bytes:
                        return None
        except httpx.HTTPError as exc:
            raise ConnectorProviderUnavailableError("monday.com could not be reached.") from exc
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


def _errors(answer: Mapping[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    """(code without case and punctuation, details) of every error."""
    raw = answer.get("errors")
    found = []
    for error in raw if isinstance(raw, list) else []:
        details = error.get("extensions") if isinstance(error, dict) else None
        details = details if isinstance(details, dict) else {}
        found.append((re.sub(r"[^a-z0-9]", "", str(details.get("code") or "").lower()), details))
    return found


def _until_midnight() -> int:
    now = datetime.now(UTC)
    midnight = (now + timedelta(days=1)).replace(hour=0, minute=1, second=0, microsecond=0)
    return int((midnight - now).total_seconds())


def _wait_seconds(headers: httpx.Headers, errors: list[tuple[str, dict[str, Any]]]) -> int:
    for _, details in errors:
        seconds = details.get("retry_in_seconds")
        if isinstance(seconds, int | float) and seconds > 0:
            return int(seconds) + (seconds > int(seconds))
    daily = any(code == "dailylimitexceeded" for code, _ in errors)
    return parse_retry_after(headers, default_seconds=_until_midnight() if daily else 60)


def _check(response: httpx.Response, answer: Mapping[str, Any]) -> None:
    errors = _errors(answer)
    # Refusals of single fields come with HTTP 200 and the real status beside the code.
    inner = [more.get("status_code") for code, more in errors if code not in _HARMLESS]
    status = max([response.status_code, *(code for code in inner if code in _CLEAR_STATUS)])
    codes = {code for code, _ in errors} - _HARMLESS
    if status == 429 or codes & _LIMITS or any("retry_in_seconds" in more for _, more in errors):
        raise ConnectorRateLimitError(
            "The call limit of the monday.com account is reached.",
            retry_after_seconds=_wait_seconds(response.headers, errors),
        )
    if status == 401 or codes & _SIGN_IN:
        raise ConnectorAuthError("monday.com refused the sign-in. Connect again.")
    if codes & _TOO_HEAVY:
        raise MondayTooHeavyError("The request is too large for monday.com.")
    if status == 403 or codes & _DENIED:
        raise ConnectorPermissionError(
            "monday.com denied access. Check the permissions of the app and of this account."
        )
    if status >= 500 or status in (408, 423) or 300 <= status < 400 or codes & _OUTAGES:
        raise ConnectorProviderUnavailableError("monday.com is not available now.")
    if status != 200 or codes:
        raise MondayRefusedError("monday.com did not accept the request.")


@asynccontextmanager
async def monday_client(
    credential: Mapping[str, Any], transport: httpx.AsyncBaseTransport | None = None
) -> AsyncIterator[MondayClient]:
    token = str(credential.get("access_token") or "").strip()
    if not token:
        raise ConnectorAuthError("The monday.com sign-in is missing. Connect again.")
    async with httpx.AsyncClient(
        timeout=TIMEOUT_SECONDS, transport=transport, follow_redirects=False
    ) as http:
        yield MondayClient(http, token)
