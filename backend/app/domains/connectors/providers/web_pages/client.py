"""GET requests to one website, each one to an address that was checked for this request.

The shared egress guard resolves the host before every request, refuses it when any of its
addresses is not public, and the connection goes to the checked address. Redirects are followed
here, one checked request at a time, and only on the same host.
"""

from __future__ import annotations

import asyncio
import zlib
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from types import TracebackType
from typing import cast

import httpx

from app.core.egress_guard import EgressBlockedError, EgressTarget, resolve_checked_target
from app.domains.connectors.providers.web_pages.addresses import canonical
from app.domains.connectors.sdk.rate_limits import parse_retry_after
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
    ConnectorRateLimitError,
)

EGRESS_TARGET: EgressTarget = "connector"
# The name in front of the slash is the one to use in robots.txt.
ROBOT = "RudixBot"
USER_AGENT = f"{ROBOT}/1.0 (reads public pages for document search)"
_MAX_REDIRECTS = 5
_TIMEOUT = httpx.Timeout(20.0)
# A whole answer, also when it arrives byte by byte.
_ANSWER_SECONDS = 45.0
_REDIRECTS = frozenset({301, 302, 303, 307, 308})
_TEMPORARY = frozenset({408, 421, 425})
_GZIP = b"\x1f\x8b"
_MAX_PARTS = 100


class UnreadableAnswerError(ConnectorContentError):
    """Too large or damaged: says nothing about whether the page exists."""


class ElsewhereError(ConnectorContentError):
    """The answer is on another host, or at a place that may not be read."""


@dataclass(frozen=True)
class WebAnswer:
    status: int
    # Where the answer came from, after redirects on the same host.
    address: str
    redirected: bool
    headers: httpx.Headers
    body: bytes


async def _no_wait() -> None:
    return None


class WebClient:
    def __init__(
        self,
        host: str,
        *,
        wait: Callable[[], Awaitable[None]] = _no_wait,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._host = host
        self._wait = wait
        self._http = httpx.AsyncClient(
            timeout=_TIMEOUT, transport=transport, follow_redirects=False, trust_env=False
        )

    async def __aenter__(self) -> WebClient:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        await self._http.aclose()

    async def get(
        self,
        address: str,
        *,
        limit: int,
        cut: bool = False,
        conditions: dict[str, str] | None = None,
        may_read: Callable[[str], bool] = lambda _: True,
    ) -> WebAnswer:
        """The answer, whatever its status, except for limits (429) and outages, which raise.
        ``cut`` takes the first ``limit`` bytes instead of refusing a longer body."""
        here = address
        for _ in range(_MAX_REDIRECTS + 1):
            await self._wait()
            try:
                async with asyncio.timeout(_ANSWER_SECONDS):
                    status, headers, body = await self._once(here, limit, cut, conditions or {})
            except (httpx.HTTPError, TimeoutError) as exc:
                raise ConnectorProviderUnavailableError("The website did not answer") from exc
            if status not in _REDIRECTS:
                return WebAnswer(status, here, here != address, headers, body)
            target = canonical(headers.get("location", ""), base=here, host=self._host)
            if target is None:
                raise ElsewhereError("The address forwards to another website")
            if not may_read(target):
                raise ElsewhereError("The address forwards to a page that is not read")
            here = target
        raise ElsewhereError("The address forwards again and again")

    async def _once(
        self, address: str, limit: int, cut: bool, conditions: dict[str, str]
    ) -> tuple[int, httpx.Headers, bytes]:
        try:
            checked = await resolve_checked_target(
                address, target=EGRESS_TARGET, require_https=True
            )
        except EgressBlockedError as exc:
            if exc.reason == "resolution":
                raise ConnectorProviderUnavailableError("The website could not be found") from exc
            raise ConnectorPermissionError("The address is not one of a public website") from exc
        request = self._http.build_request(
            "GET",
            checked.pinned_url,
            headers={
                "Host": checked.host_header,
                "User-Agent": USER_AGENT,
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.5",
                # Unpacked here with a limit; other packings are not asked for.
                "Accept-Encoding": "gzip",
                **conditions,
            },
            extensions={"sni_hostname": checked.host},
        )
        response = await self._http.send(request, stream=True)
        try:
            _check_status(response)
            if response.status_code != 200:
                return response.status_code, response.headers, b""
            packed = response.headers.get("content-encoding", "identity").strip().lower()
            raw = await _read(response, limit, cut)
        finally:
            await response.aclose()
            # A page may set cookies; the next request is a stranger again.
            self._http.cookies.clear()
        if packed in ("gzip", "x-gzip"):
            raw = unpacked(raw, limit, cut=cut)
        elif packed not in ("", "identity"):
            raise UnreadableAnswerError("The page is packed in a way nobody asked for")
        return response.status_code, response.headers, raw


def _check_status(response: httpx.Response) -> None:
    status = response.status_code
    if status == 429 or (status == 503 and "retry-after" in response.headers):
        raise ConnectorRateLimitError(
            "The website asks for fewer requests",
            retry_after_seconds=parse_retry_after(response.headers),
        )
    if status >= 500 or status in _TEMPORARY:
        raise ConnectorProviderUnavailableError(f"The website answered with status {status}")


async def _read(response: httpx.Response, limit: int, cut: bool) -> bytes:
    """The body as sent. ``aiter_bytes`` would unpack it without a limit."""
    body = bytearray()
    async for chunk in cast(httpx.AsyncByteStream, response.stream):
        body.extend(chunk)
        if len(body) > limit:
            if cut:
                return bytes(body[:limit])
            raise UnreadableAnswerError("The page is too large")
    return bytes(body)


def unpacked(data: bytes, limit: int, *, cut: bool = False) -> bytes:
    """Never more than ``limit`` bytes in memory, however small ``data`` is."""
    body = bytearray()
    # RFC 1952, 2.2: a file can have several parts, one after the other.
    for _ in range(_MAX_PARTS):
        unpacker = zlib.decompressobj(16 + zlib.MAX_WBITS)
        try:
            body += unpacker.decompress(data, limit + 1 - len(body))
        except zlib.error as exc:
            raise UnreadableAnswerError("The page is damaged") from exc
        if cut and (len(body) >= limit or not unpacker.eof):
            return bytes(body[:limit])
        if len(body) > limit:
            raise UnreadableAnswerError("The page is too large")
        if not unpacker.eof:
            raise UnreadableAnswerError("The page is not complete")
        data = unpacker.unused_data
        if not data.startswith(_GZIP):
            return bytes(body)
    raise UnreadableAnswerError("The page is packed in too many parts")
