"""GitLab REST calls: fixed host, bounded answers, errors of the connector contract.

The token goes to ``gitlab.com`` only and redirects are refused. The address of a next page is
never followed: only its paging value is taken, after a look at its host.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass
from types import TracebackType
from typing import Any
from urllib.parse import parse_qs, quote, urlsplit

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

HOST = "gitlab.com"
API_PATH = "/api/v4"
PAGE_SIZE = 100
MAX_JSON_BYTES = 40 * 1024 * 1024
_TIMEOUT = httpx.Timeout(30.0, connect=10.0)
_NEXT = re.compile(r'<([^<>]*)>\s*;\s*rel="next"')
_TEMPORARY = frozenset({408, 425})
Params = dict[str, str | int]


class GitLabNotFoundError(ConnectorPermissionError):
    """404: GitLab gives the same answer for "deleted" and "you may not see it"."""


class GitLabStatusError(ConnectorContentError):
    """A status without a meaning of its own."""

    def __init__(self, status: int) -> None:
        super().__init__(f"GitLab answered with status {status}")
        self.status = status


@dataclass(frozen=True)
class Page:
    entries: list[dict[str, Any]]
    next_url: str | None

    @property
    def has_next(self) -> bool:
        return self.next_url is not None

    def next_value(self, name: str) -> str | None:
        """The paging value of the next page's address; None on the last page."""
        if self.next_url is None:
            return None
        parts = urlsplit(self.next_url)
        if parts.scheme != "https" or parts.netloc != HOST:
            raise ConnectorContentError("GitLab named a next page on an unexpected host")
        values = parse_qs(parts.query).get(name)
        if not values:
            raise ConnectorContentError("GitLab named a next page without its position")
        return values[0]


def is_plain_path(path: str) -> bool:
    """No part of the path is empty or leads to another level."""
    return all(part not in {"", ".", ".."} for part in path.split("/"))


def api_path(*segments: str) -> str:
    """A path from raw segments, each encoded as one, slashes included."""
    if not all(is_plain_path(segment) for segment in segments):
        raise ConnectorContentError("GitLab path is not valid")
    return "/" + "/".join(quote(segment, safe="") for segment in segments)


def project_path(project_id: str, *segments: str) -> str:
    return api_path("projects", project_id, *segments)


def as_object(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ConnectorContentError("GitLab sent an answer without the expected fields")
    return value


def _wait(headers: httpx.Headers) -> int:
    if not headers.get("retry-after"):
        try:
            return max(1, int(headers.get("ratelimit-reset", "")) - int(time.time()) + 1)
        except ValueError:
            pass
    return parse_retry_after(headers)


def _raise_for_status(status: int, headers: httpx.Headers) -> None:
    if status == 200:
        return
    if status == 429:
        raise ConnectorRateLimitError(
            "GitLab rate limit reached", retry_after_seconds=_wait(headers)
        )
    if status == 401:
        raise ConnectorAuthError("GitLab rejected the sign-in; connect again")
    if status == 403:
        raise ConnectorPermissionError(
            "GitLab denied access; sign in with an account that has at least the Reporter role"
        )
    if status == 404:
        raise GitLabNotFoundError(
            "GitLab did not find a chosen project or a part of it, or may not show it"
        )
    if status >= 500 or status in _TEMPORARY:
        raise ConnectorProviderUnavailableError(f"GitLab is unavailable (status {status})")
    raise GitLabStatusError(status)


class GitLabClient:
    def __init__(self, token: str, *, transport: httpx.AsyncBaseTransport | None = None) -> None:
        if not token:
            raise ConnectorAuthError("GitLab connection has no access token")
        self.calls = 0
        self._http = httpx.AsyncClient(
            transport=transport,
            timeout=_TIMEOUT,
            follow_redirects=False,
            headers={"Authorization": f"Bearer {token}", "User-Agent": "knowledge-connector"},
        )

    async def __aenter__(self) -> GitLabClient:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        await self._http.aclose()

    async def get_raw(
        self, path: str, params: Params | None = None, *, max_bytes: int
    ) -> tuple[bytes, httpx.Headers]:
        self.calls += 1
        body = bytearray()
        try:
            async with self._http.stream(
                "GET", f"https://{HOST}{API_PATH}{path}", params=params
            ) as response:
                _raise_for_status(response.status_code, response.headers)
                async for chunk in response.aiter_bytes():
                    body += chunk
                    if len(body) > max_bytes:
                        raise ConnectorContentError("GitLab answer is larger than the limit")
                return bytes(body), response.headers
        except httpx.HTTPError as exc:
            raise ConnectorProviderUnavailableError(
                f"GitLab could not be reached ({type(exc).__name__})"
            ) from None

    async def _get_json(self, path: str, params: Params | None) -> tuple[Any, httpx.Headers]:
        body, headers = await self.get_raw(path, params, max_bytes=MAX_JSON_BYTES)
        try:
            return read_json(body), headers
        except ValueError:
            raise ConnectorProviderUnavailableError("GitLab sent an unreadable answer") from None

    async def get_object(self, path: str) -> dict[str, Any]:
        return as_object((await self._get_json(path, None))[0])

    async def get_page(self, path: str, params: Params) -> Page:
        entries, headers = await self._get_json(path, params)
        if not isinstance(entries, list) or not all(isinstance(e, dict) for e in entries):
            raise ConnectorContentError("GitLab sent a list page without a list")
        found = _NEXT.search(headers.get("link", ""))
        return Page(entries, found[1] if found else None)

    async def get_all(
        self, path: str, params: Params | None = None, *, max_pages: int
    ) -> tuple[list[dict[str, Any]], bool]:
        """Every entry of a list with page numbers, and True when ``max_pages`` cut it."""
        entries: list[dict[str, Any]] = []
        for number in range(1, max_pages + 1):
            page = await self.get_page(
                path, {**(params or {}), "per_page": PAGE_SIZE, "page": number}
            )
            entries += page.entries
            if not page.has_next:
                return entries, False
        return entries, True
