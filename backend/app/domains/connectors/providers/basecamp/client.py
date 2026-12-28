"""Calls to the Basecamp API: GET only, fixed hosts, error mapping, size limits.

Only ``api_url`` hosts and the sign-in host get the token. A file download is forwarded to a
short-lived address, which is called without it.
"""

from __future__ import annotations

import re
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from typing import Any
from urllib.parse import urljoin, urlsplit

import httpx

from app.core.config import settings
from app.domains.connectors.sdk.json_text import read_json
from app.domains.connectors.sdk.rate_limits import parse_retry_after
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
    ConnectorRateLimitError,
)

API_HOST = "3.basecampapi.com"
API_URL = f"https://{API_HOST}"
AUTHORIZATION_URL = "https://launchpad.37signals.com/authorization.json"
TIMEOUT_SECONDS = 60.0
MAX_ANSWER_BYTES = 20 * 1024 * 1024
DEFAULT_WAIT_SECONDS = 10
MAX_REDIRECTS = 3
# Where a forwarded download may lead. They never get the token.
_FILE_DOMAINS = ("basecamp.com", "basecampapi.com", "basecamp-static.com")
_NEXT = re.compile(r'<([^<>]*)>\s*;\s*rel="next"')


def user_agent() -> str:
    """Basecamp refuses requests without a name and a way to reach whoever runs the app: here
    the web address of this installation."""
    return f"Rudix-Connector ({str(settings.frontend_base_url).rstrip('/')})"


class BasecampNotFoundError(ConnectorContentError):
    """Basecamp says it does not exist, or the account may not see it."""


class BasecampRefusedError(ConnectorContentError):
    """Basecamp does not hand out this one thing."""


class BasecampClosedError(BasecampRefusedError):
    """403: the account may not see this one thing."""


class BasecampClient:
    def __init__(self, http: httpx.AsyncClient, token: str) -> None:
        self._http = http
        self._token = token
        # Requests made through this client, to keep one page of a pass small.
        self.calls = 0

    async def get(self, url: str) -> tuple[Any, str]:
        """The JSON of one answer and the address of the next page, or ''."""
        status, headers, body = await self._send(url, MAX_ANSWER_BYTES)
        if body is None:
            raise BasecampRefusedError("The answer of Basecamp is too large.")
        _check(status, headers)
        try:
            answer = read_json(body)
        except ValueError as exc:
            raise ConnectorProviderUnavailableError("Basecamp sent an unreadable answer.") from exc
        found = _NEXT.search(headers.get("link", "")[:4000])
        return answer, found.group(1) if found else ""

    async def one(self, account: str, path: str) -> dict[str, Any]:
        answer, _ = await self.get(f"{API_URL}/{account}{path}")
        if not isinstance(answer, dict):
            raise ConnectorProviderUnavailableError("Basecamp sent an unreadable answer.")
        return answer

    async def rows(self, account: str, url: str) -> tuple[list[dict[str, Any]], str]:
        """One page of a list and the address of the next one, which stays in the account."""
        answer, following = await self.get(url)
        if not isinstance(answer, list):
            raise ConnectorProviderUnavailableError("Basecamp sent an unreadable list.")
        if following and not is_api_address(following, account):
            raise ConnectorProviderUnavailableError("Basecamp named an unexpected next page.")
        return [row for row in answer if isinstance(row, dict)], following

    async def all_rows(
        self, account: str, path: str, max_pages: int
    ) -> tuple[list[dict[str, Any]], bool]:
        """Every page of a list; True when there were more pages than ``max_pages``."""
        url = f"{API_URL}/{account}{path}"
        found: list[dict[str, Any]] = []
        for _ in range(max_pages):
            rows, url = await self.rows(account, url)
            found += rows
            if not url:
                return found, False
        return found, True

    async def download(self, account: str, url: str, max_bytes: int) -> bytes | None:
        """The bytes of an uploaded file, or None when it is larger than ``max_bytes``."""
        if not is_api_address(url, account):
            raise ConnectorContentError("Basecamp named an unexpected address for a file.")
        for _ in range(MAX_REDIRECTS + 1):
            status, headers, body = await self._send(url, max_bytes)
            if status in (301, 302, 303, 307, 308):
                url = urljoin(url, headers.get("location", ""))
                _file_host(url)
                continue
            if body is None:
                return None
            if status == 403 or (status == 401 and _file_host(url) != API_HOST):
                # A short-lived file address that refuses, or one file that is closed.
                raise ConnectorContentError("Basecamp does not hand out this file.")
            _check(status, headers)
            return body
        raise ConnectorContentError("The Basecamp file was forwarded too often.")

    async def _send(self, url: str, max_bytes: int) -> tuple[int, httpx.Headers, bytes | None]:
        host = _file_host(url)
        headers = {"User-Agent": user_agent(), "Accept": "application/json"}
        if host == API_HOST or url == AUTHORIZATION_URL:
            headers["Authorization"] = f"Bearer {self._token}"
        body = bytearray()
        self.calls += 1
        try:
            async with self._http.stream("GET", url, headers=headers) as response:
                if response.status_code == 200:
                    async for chunk in response.aiter_bytes():
                        body.extend(chunk)
                        if len(body) > max_bytes:
                            return response.status_code, response.headers, None
        except httpx.HTTPError as exc:
            raise ConnectorProviderUnavailableError("Basecamp could not be reached.") from exc
        return response.status_code, response.headers, bytes(body)


def is_api_address(url: str, account: str) -> bool:
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return False
    return (
        parts.scheme == "https"
        and parts.netloc.rsplit(":", 1)[0] == API_HOST
        and port in (None, 443)
        and parts.path.startswith(f"/{account}/")
        and "/../" not in parts.path
        and "%2e" not in parts.path.lower()
    )


def _file_host(url: str) -> str:
    """The host of a Basecamp address; any other address is refused before it is called."""
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError as exc:
        raise ConnectorContentError("Basecamp named an unreadable address.") from exc
    host = parts.hostname or ""
    trusted = url == AUTHORIZATION_URL or any(
        host == domain or host.endswith(f".{domain}") for domain in _FILE_DOMAINS
    )
    if parts.scheme != "https" or port not in (None, 443) or "@" in parts.netloc or not trusted:
        raise ConnectorContentError("Basecamp named an unexpected address for a file.")
    return host


def _check(status: int, headers: httpx.Headers) -> None:
    if status == 200:
        return
    if status == 429:
        raise ConnectorRateLimitError(
            "The call limit of Basecamp is reached.",
            retry_after_seconds=parse_retry_after(headers, default_seconds=DEFAULT_WAIT_SECONDS),
        )
    if status == 401:
        raise ConnectorAuthError("Basecamp refused the sign-in. Connect Basecamp again.")
    if status == 404:
        if headers.get("reason", "").strip().lower() == "account inactive":
            # Everything answers 404 then; nothing may be taken for deleted.
            raise ConnectorPermissionError("The Basecamp account is inactive.")
        raise BasecampNotFoundError("Basecamp does not have it any more.")
    if status in (408, 425) or status >= 500 or 300 <= status < 400:
        raise ConnectorProviderUnavailableError("Basecamp is not available now.")
    refused = BasecampClosedError if status == 403 else BasecampRefusedError
    raise refused("Basecamp did not hand this out.")


@asynccontextmanager
async def basecamp_client(
    credential: Mapping[str, Any], transport: httpx.AsyncBaseTransport | None = None
) -> AsyncIterator[BasecampClient]:
    token = str(credential.get("access_token") or "").strip()
    if not token or not token.isascii() or not token.isprintable():
        raise ConnectorAuthError("The Basecamp sign-in is missing. Connect Basecamp again.")
    async with httpx.AsyncClient(
        timeout=TIMEOUT_SECONDS, transport=transport, follow_redirects=False
    ) as http:
        yield BasecampClient(http, token)
