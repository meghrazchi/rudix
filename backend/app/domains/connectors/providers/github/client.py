"""GitHub REST calls: fixed host, bounded answers, errors of the connector contract.

The token goes to ``api.github.com`` only. Redirects are refused, except for the repository
lookup (a renamed repository), and there only on the same host. Paging uses page numbers; the
``Link`` header only says whether another page exists, its address is never followed.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from types import TracebackType
from typing import Any
from urllib.parse import quote, urljoin, urlsplit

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

API_HOST = "api.github.com"
API_VERSION = "2022-11-28"
PAGE_SIZE = 100
MAX_JSON_BYTES = 40 * 1024 * 1024
MAX_REDIRECTS = 3
_TIMEOUT = httpx.Timeout(30.0, connect=10.0)
_REDIRECTS = frozenset({301, 302, 303, 307, 308})
_JSON = "application/vnd.github+json"
_RAW = "application/vnd.github.raw+json"
Params = dict[str, str | int]


class GitHubNotFoundError(ConnectorPermissionError):
    """404: GitHub gives the same answer for "deleted" and "you may not see it"."""


class GitHubStatusError(ConnectorContentError):
    """A status without a meaning of its own; the caller decides."""

    def __init__(self, status: int) -> None:
        super().__init__(f"GitHub answered with status {status}")
        self.status = status


@dataclass(frozen=True)
class Page:
    entries: list[dict[str, Any]]
    has_next: bool


def api_path(*segments: str) -> str:
    """A path from raw segments; none of them can add a level or leave the path."""
    if any(segment in {"", ".", ".."} for segment in segments):
        raise ConnectorContentError("GitHub path is not valid")
    return "/" + "/".join(quote(segment, safe="") for segment in segments)


def repository_path(full_name: str, *segments: str) -> str:
    return api_path("repos", *full_name.split("/"), *segments)


def as_object(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ConnectorContentError("GitHub sent an answer without the expected fields")
    return value


def _rate_limit_wait(status: int, headers: httpx.Headers, body: bytes) -> int | None:
    """Seconds to wait when the answer is a primary or secondary limit, else None.

    GitHub uses 403 and 429 for both limits, and 403 also for missing permissions.
    """
    if status not in {403, 429}:
        return None
    if headers.get("retry-after"):
        return parse_retry_after(headers)
    if headers.get("x-ratelimit-remaining") == "0":
        try:
            return max(1, int(headers.get("x-ratelimit-reset", "")) - int(time.time()) + 1)
        except ValueError:
            return 60
    text = body[:4096].lower()
    if status == 429 or b"rate limit" in text or b"abuse detection" in text:
        return 60
    return None


def _raise_for_status(status: int, headers: httpx.Headers, body: bytes) -> None:
    if status == 200:
        return
    wait = _rate_limit_wait(status, headers, body)
    if wait is not None:
        raise ConnectorRateLimitError("GitHub rate limit reached", retry_after_seconds=wait)
    if status == 401:
        raise ConnectorAuthError("GitHub rejected the sign-in; connect again")
    if status == 403:
        raise ConnectorPermissionError("GitHub denied access")
    if status == 404:
        raise GitHubNotFoundError("GitHub did not find the resource or may not show it")
    if status >= 500:
        raise ConnectorProviderUnavailableError(f"GitHub is unavailable (status {status})")
    raise GitHubStatusError(status)


class GitHubClient:
    def __init__(self, token: str, *, transport: httpx.AsyncBaseTransport | None = None) -> None:
        if not token:
            raise ConnectorAuthError("GitHub connection has no access token")
        self.calls = 0
        self._http = httpx.AsyncClient(
            transport=transport,
            timeout=_TIMEOUT,
            follow_redirects=False,
            headers={
                "Authorization": f"Bearer {token}",
                "User-Agent": "knowledge-connector",
                "X-GitHub-Api-Version": API_VERSION,
            },
        )

    async def __aenter__(self) -> GitHubClient:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        await self._http.aclose()

    async def _send(
        self, url: str, params: Params | None, *, accept: str, max_bytes: int
    ) -> tuple[int, httpx.Headers, bytes]:
        self.calls += 1
        body = bytearray()
        try:
            async with self._http.stream(
                "GET", url, params=params, headers={"Accept": accept}
            ) as response:
                async for chunk in response.aiter_bytes():
                    body += chunk
                    if len(body) > max_bytes:
                        raise ConnectorContentError("GitHub answer is larger than the limit")
                return response.status_code, response.headers, bytes(body)
        except httpx.HTTPError as exc:
            raise ConnectorProviderUnavailableError(
                f"GitHub could not be reached ({type(exc).__name__})"
            ) from None

    async def _get(
        self, path: str, params: Params | None, *, accept: str, max_bytes: int
    ) -> tuple[httpx.Headers, bytes]:
        status, headers, body = await self._send(
            f"https://{API_HOST}{path}", params, accept=accept, max_bytes=max_bytes
        )
        _raise_for_status(status, headers, body)
        return headers, body

    async def get_json(self, path: str, params: Params | None = None) -> tuple[Any, httpx.Headers]:
        headers, body = await self._get(path, params, accept=_JSON, max_bytes=MAX_JSON_BYTES)
        return _parse(body), headers

    async def get_object(self, path: str, params: Params | None = None) -> dict[str, Any]:
        return as_object((await self.get_json(path, params))[0])

    async def get_page(
        self, path: str, params: Params | None = None, *, key: str | None = None
    ) -> Page:
        """One page of a list; ``key`` names the field that holds it."""
        data, headers = await self.get_json(path, {"per_page": PAGE_SIZE, **(params or {})})
        entries = as_object(data).get(key) if key is not None else data
        if not isinstance(entries, list) or not all(isinstance(e, dict) for e in entries):
            raise ConnectorContentError("GitHub sent a list page without a list")
        return Page(entries, 'rel="next"' in headers.get("link", ""))

    async def get_all(
        self, path: str, *, max_pages: int, key: str | None = None
    ) -> tuple[list[dict[str, Any]], bool]:
        """Every entry, and True when ``max_pages`` cut the list."""
        entries: list[dict[str, Any]] = []
        for number in range(1, max_pages + 1):
            page = await self.get_page(path, {"page": number}, key=key)
            entries += page.entries
            if not page.has_next:
                return entries, False
        return entries, True

    async def get_raw(self, path: str, *, max_bytes: int) -> bytes:
        return (await self._get(path, None, accept=_RAW, max_bytes=max_bytes))[1]

    async def get_repository(self, name: str) -> dict[str, Any]:
        """The repository behind ``owner/name``, also after a rename."""
        url = f"https://{API_HOST}{repository_path(name)}"
        for _ in range(MAX_REDIRECTS + 1):
            status, headers, body = await self._send(
                url, None, accept=_JSON, max_bytes=MAX_JSON_BYTES
            )
            if status not in _REDIRECTS:
                _raise_for_status(status, headers, body)
                return as_object(_parse(body))
            url = urljoin(url, headers.get("location", ""))
            target = urlsplit(url)
            if target.scheme != "https" or target.netloc != API_HOST:
                raise ConnectorContentError("GitHub redirected to an unexpected host")
        raise ConnectorContentError("GitHub redirected too often")


def _parse(body: bytes) -> Any:
    try:
        return read_json(body)
    except ValueError:
        raise ConnectorProviderUnavailableError("GitHub sent an unreadable answer") from None
