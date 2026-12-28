"""Bitbucket Cloud REST calls: fixed host, bounded answers, errors of the connector contract.

The token goes to ``api.bitbucket.org`` only and redirects are refused. Bitbucket asks clients to
follow the address of the next page as it is; it is followed only on that host.
"""

from __future__ import annotations

from dataclasses import dataclass
from types import TracebackType
from typing import Any
from urllib.parse import quote, urlsplit

import httpx

from app.domains.connectors.providers.bitbucket.settings import repository_key
from app.domains.connectors.sdk.json_text import read_json
from app.domains.connectors.sdk.rate_limits import parse_retry_after
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
    ConnectorRateLimitError,
)

HOST = "api.bitbucket.org"
API_PATH = "/2.0"
PAGE_SIZE = 100
MAX_JSON_BYTES = 40 * 1024 * 1024
# Calls are counted over the last hour and Bitbucket does not say when there is room again, so a
# quarter of that hour is waited when the answer names no time.
DEFAULT_WAIT_SECONDS = 900
_TIMEOUT = httpx.Timeout(30.0, connect=10.0)
_TEMPORARY = frozenset({408, 425})
_TOO_MUCH_WORK = 555
Params = dict[str, str | int]


class BitbucketNotFoundError(ConnectorPermissionError):
    """404: gone, or not to be seen by the signed-in person."""


class BitbucketTimeoutError(ConnectorProviderUnavailableError):
    """555: Bitbucket gave up on this question; a smaller one may work."""


class BitbucketTooLargeError(ConnectorContentError):
    """The answer is above the limit of the caller."""


class BitbucketUnreadableError(ConnectorContentError):
    """One file is refused; the rest of the repository can be read."""


class BitbucketStatusError(ConnectorContentError):
    """A status without a meaning of its own."""

    def __init__(self, status: int) -> None:
        super().__init__(f"Bitbucket answered with status {status}")
        self.status = status


@dataclass(frozen=True)
class Page:
    entries: list[dict[str, Any]]
    next_url: str | None


def is_plain_path(path: str) -> bool:
    """No part of the path is empty or leads to another level."""
    return all(part not in {"", ".", ".."} for part in path.split("/"))


def api_path(*segments: str) -> str:
    """A path from raw segments, each encoded as one."""
    if not all(is_plain_path(segment) for segment in segments):
        raise ConnectorContentError("Bitbucket path is not valid")
    return "/" + "/".join(quote(segment, safe="") for segment in segments)


def split_key(key: str) -> tuple[str, str]:
    """Workspace and repository as Bitbucket takes them in an address: ids in braces."""
    workspace, repository = repository_key(key).split("/")
    return f"{{{workspace}}}", f"{{{repository}}}"


def repository_path(key: str, *segments: str) -> str:
    return api_path("repositories", *split_key(key), *segments)


def readers_path(key: str) -> str:
    """The effective permission of every person on a repository; only its admins may ask."""
    workspace, repository = split_key(key)
    return api_path("workspaces", workspace, "permissions", "repositories", repository)


def source_path(key: str, commit: str, path: str) -> str:
    """A file or folder in a commit. The address of the top folder ends with a slash."""
    return repository_path(key, "src", commit, *(path.split("/") if path else ())) + (
        "" if path else "/"
    )


def as_object(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ConnectorContentError("Bitbucket sent an answer without the expected fields")
    return value


def _checked_next(url: str) -> str:
    parts = urlsplit(url)
    if parts.scheme != "https" or parts.netloc != HOST or not parts.path.startswith("/2.0/"):
        raise ConnectorContentError("Bitbucket named a next page on an unexpected host")
    return url


def _raise_for_status(status: int, headers: httpx.Headers) -> None:
    if status == 200:
        return
    if status == 429:
        raise ConnectorRateLimitError(
            "Bitbucket rate limit reached",
            retry_after_seconds=parse_retry_after(headers, default_seconds=DEFAULT_WAIT_SECONDS),
        )
    if status == 401:
        raise ConnectorAuthError("Bitbucket rejected the sign-in; connect again")
    if status == 403:
        raise ConnectorPermissionError(
            "Bitbucket denied access; sign in with an account that can read the chosen repositories"
        )
    if status == 404:
        raise BitbucketNotFoundError(
            "Bitbucket did not find a chosen repository or a part of it, or may not show it"
        )
    if status == _TOO_MUCH_WORK:
        raise BitbucketTimeoutError("Bitbucket took too long to answer (status 555)")
    if status >= 500 or status in _TEMPORARY:
        raise ConnectorProviderUnavailableError(f"Bitbucket is unavailable (status {status})")
    raise BitbucketStatusError(status)


class BitbucketClient:
    def __init__(self, token: str, *, transport: httpx.AsyncBaseTransport | None = None) -> None:
        if not token:
            raise ConnectorAuthError("Bitbucket connection has no access token")
        self.calls = 0
        self._http = httpx.AsyncClient(
            transport=transport,
            timeout=_TIMEOUT,
            follow_redirects=False,
            headers={"Authorization": f"Bearer {token}", "User-Agent": "knowledge-connector"},
        )

    async def __aenter__(self) -> BitbucketClient:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        await self._http.aclose()

    async def _get(self, url: str, params: Params | None, max_bytes: int) -> bytes:
        self.calls += 1
        body = bytearray()
        try:
            async with self._http.stream("GET", url, params=params) as response:
                _raise_for_status(response.status_code, response.headers)
                async for chunk in response.aiter_bytes():
                    body += chunk
                    if len(body) > max_bytes:
                        raise BitbucketTooLargeError("Bitbucket answer is larger than the limit")
                return bytes(body)
        except httpx.HTTPError as exc:
            raise ConnectorProviderUnavailableError(
                f"Bitbucket could not be reached ({type(exc).__name__})"
            ) from None

    async def get_raw(self, path: str, *, max_bytes: int) -> bytes:
        return await self._get(f"https://{HOST}{API_PATH}{path}", None, max_bytes)

    async def _get_json(self, url: str, params: Params | None) -> dict[str, Any]:
        body = await self._get(url, params, MAX_JSON_BYTES)
        try:
            value = read_json(body)
        except ValueError:
            raise ConnectorProviderUnavailableError("Bitbucket sent an unreadable answer") from None
        return as_object(value)

    async def get_object(self, path: str, params: Params | None = None) -> dict[str, Any]:
        return await self._get_json(f"https://{HOST}{API_PATH}{path}", params)

    async def get_page(self, path: str, params: Params, *, next_url: str | None = None) -> Page:
        """The first page of a list, or the one ``next_url`` of the page before names."""
        if next_url is not None:
            data = await self._get_json(_checked_next(next_url), None)
        else:
            data = await self.get_object(path, params)
        entries = data.get("values")
        if not isinstance(entries, list) or not all(isinstance(e, dict) for e in entries):
            raise ConnectorContentError("Bitbucket sent a list page without a list")
        following = data.get("next")
        if following is None:
            return Page(entries, None)
        if following == next_url:
            raise ConnectorContentError("Bitbucket repeats a list; the sync was stopped")
        return Page(entries, _checked_next(str(following)))

    async def get_all(
        self, path: str, params: Params | None = None, *, max_pages: int
    ) -> tuple[list[dict[str, Any]], bool]:
        """Every entry of a list, and True when ``max_pages`` cut it."""
        entries: list[dict[str, Any]] = []
        next_url = None
        for _ in range(max_pages):
            page = await self.get_page(
                path, {**(params or {}), "pagelen": PAGE_SIZE}, next_url=next_url
            )
            entries += page.entries
            next_url = page.next_url
            if next_url is None:
                return entries, False
        return entries, True
