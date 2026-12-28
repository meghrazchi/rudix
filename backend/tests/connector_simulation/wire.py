"""The pretend internet: every httpx request of the connectors ends here.

Installed at the one place all of them share, ``httpx.AsyncHTTPTransport``. A request that no
simulated service documents is a problem, and a test with a problem fails even when the
connector swallowed the error.
"""

from __future__ import annotations

import asyncio
import json
import re
import ssl
from collections.abc import AsyncIterator, Callable, Iterable
from dataclasses import dataclass, field
from json import dumps
from typing import Any, Protocol
from urllib.parse import parse_qsl, unquote

import httpx
import pytest


class Answer(httpx.Response):
    """JSON goes out as ASCII, as many services send it: so half a character pair can too."""

    def __init__(self, status_code: int, *, json: Any = None, **kwargs: Any) -> None:
        if json is not None:
            kwargs["content"] = dumps(json).encode()
            kwargs["headers"] = {"content-type": "application/json", **kwargs.get("headers", {})}
        super().__init__(status_code, **kwargs)


MAX_REQUESTS = 5000
MAX_DRIPS = 400
_pause = asyncio.sleep


class Hung(BaseException):
    """The connector would never come back. Not an ``Exception``, so nothing can swallow it."""


class UndocumentedCallError(AssertionError):
    """The provider's documentation does not have this request."""


@dataclass
class Call:
    """One request, already split into its parts."""

    request: httpx.Request
    method: str
    host: str
    path: str
    query: dict[str, str]
    form: dict[str, str] = field(default_factory=dict)
    json: Any = None
    route: str = ""

    @classmethod
    def of(cls, request: httpx.Request) -> Call:
        kind = request.headers.get("content-type", "").split(";")[0]
        content = request.content
        pairs = parse_qsl(request.url.query.decode(), keep_blank_values=True)
        query: dict[str, str] = {}
        for name, value in pairs:
            # Only a list such as ``role[]=a&role[]=b`` may name a parameter again.
            assert name not in query or name.endswith("[]"), "a parameter is sent twice"
            query[name] = f"{query[name]},{value}" if name in query else value
        return cls(
            request=request,
            method=request.method,
            host=request.url.host,
            path=unquote(request.url.raw_path.decode().split("?")[0]),
            query=query,
            form=dict(parse_qsl(content.decode(), keep_blank_values=True))
            if kind == "application/x-www-form-urlencoded"
            else {},
            json=json.loads(content) if kind == "application/json" and content else None,
        )

    @property
    def headers(self) -> httpx.Headers:
        return self.request.headers

    def everything(self) -> str:
        """All text of the request, to look for things that must not be in it."""
        headers = "\n".join(f"{name}: {value}" for name, value in self.headers.items())
        body = self.request.content.decode("utf-8", "replace")
        return f"{unquote(str(self.request.url))}\n{headers}\n{body}"


class Peer(Protocol):
    """What the internet needs to know about a simulated service."""

    name: str

    # The provider documents that its key goes into the address.
    @property
    def key_in_address(self) -> bool: ...

    def serves(self, call: Call) -> bool: ...

    def knows(self, call: Call) -> bool: ...

    def may_get_token(self, call: Call) -> bool: ...

    def secrets(self) -> Iterable[str]: ...

    def answer(self, call: Call) -> Answer: ...


@dataclass
class Fault:
    """An answer or exception in place of the real one, for the calls ``matches`` names."""

    make: Callable[[Call, Clock], Answer]
    matches: Callable[[Call], bool]
    times: int = 1
    hits: int = 0


@dataclass
class Clock:
    """Time of the event loop that jumps ahead instead of waiting.

    Everything that waits through asyncio (``sleep``, ``timeout``) sees the jump, so hours of
    waiting take no time and a limit in the product still fires.
    """

    ahead: float = 0.0
    slept: list[float] = field(default_factory=list)

    def install(self, patch: pytest.MonkeyPatch) -> None:
        loop = asyncio.get_running_loop()
        real = loop.time
        patch.setattr(loop, "time", lambda: real() + self.ahead)
        patch.setattr(asyncio, "sleep", self.sleep)

    async def sleep(self, seconds: float, result: Any = None) -> Any:
        if getattr(asyncio.current_task().get_coro(), "__qualname__", "") == "Pulse._run":
            # The heartbeat waits beside the work: it sees time pass, it does not make it pass.
            return await _pause(seconds, result)
        self.slept.append(float(seconds))
        await self.pass_time(seconds)
        return result

    async def pass_time(self, seconds: float) -> None:
        self.ahead += max(0.0, float(seconds))
        await _pause(0)


@dataclass
class Internet:
    clock: Clock = field(default_factory=Clock)
    peers: list[Any] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    calls: list[Call] = field(default_factory=list)
    faults: list[Fault] = field(default_factory=list)
    # Seconds every answer takes.
    delay: float = 0

    def problem(self, call: Call, text: str) -> None:
        self.problems.append(f"{call.method} {call.host}{call.path}: {text}")

    async def handle(self, request: httpx.Request) -> Answer:
        await request.aread()
        call = Call.of(request)
        self.calls.append(call)
        if len(self.calls) > MAX_REQUESTS:
            raise Hung("the connector never stops asking")
        limits = request.extensions.get("timeout") or {}
        if any(limits.get(name) is None for name in ("connect", "read", "write", "pool")):
            self.problem(call, "sent without a time limit")
        await self.clock.pass_time(self.delay)
        if self.delay >= (limits.get("read") or 1e9):
            raise httpx.ReadTimeout("simulated", request=request)
        peer = self._peer(call)
        self._check_secrets(call, peer)
        try:
            answer: Answer = self._faulty(call) or peer.answer(call)
        except UndocumentedCallError as exc:
            self.problem(call, str(exc))
            raise
        return answer

    def _peer(self, call: Call) -> Any:
        if call.request.url.scheme != "https" or call.request.url.port not in (None, 443):
            self.problem(call, "is not a plain https address")
        serving = [peer for peer in self.peers if peer.serves(call)]
        if not serving:
            self.problem(call, "goes to a host that is not the provider's")
            raise UndocumentedCallError("unknown host")
        # Two customers of one provider share its hosts; the token says who is asking.
        return next((peer for peer in serving if peer.knows(call)), serving[0])

    def _check_secrets(self, call: Call, peer: Any) -> None:
        text = call.everything()
        address = f"{call.request.url}\n{unquote(str(call.request.url))}"
        if not peer.key_in_address and any(secret in address for secret in peer.secrets()):
            self.problem(call, "has a token or secret in the address")
        for other in self.peers:
            if (other is not peer or not peer.may_get_token(call)) and any(
                secret in text for secret in other.secrets()
            ):
                self.problem(call, f"carries a secret of {other.name}")

    def _faulty(self, call: Call) -> Answer | None:
        for fault in self.faults:
            if fault.hits < fault.times and fault.matches(call):
                fault.hits += 1
                return fault.make(call, self.clock)
        return None


def fault_reply(kind: str) -> Callable[[Call, Clock], Answer]:
    """What a service in trouble sends. ``kind`` is a status code or a name."""

    def make(call: Call, clock: Clock) -> Answer:
        if kind.isdigit():
            return Answer(int(kind), json={"message": "simulated outage"})
        if kind == "timeout":
            raise httpx.ReadTimeout("simulated", request=call.request)
        if kind == "refused":
            raise httpx.ConnectError("simulated", request=call.request)
        if kind == "broken":
            raise httpx.RemoteProtocolError("simulated", request=call.request)
        if kind == "cut_off":
            return Answer(
                200, content=b'{"results": [{"id": "1", "na', headers={"content-type": JSON}
            )
        if kind == "empty":
            return Answer(200, content=b"", headers={"content-type": JSON})
        if kind == "html":
            return Answer(200, html="<html><body>Service temporarily unavailable</body></html>")
        if kind == "drip":
            return Answer(200, content=_drip(clock), headers={"content-type": JSON})
        raise AssertionError(f"unknown fault {kind}")

    return make


JSON = "application/json"


async def _drip(clock: Clock) -> AsyncIterator[bytes]:
    """One byte at a time, each just inside the read limit: no single wait is too long."""
    for _ in range(MAX_DRIPS):
        await clock.pass_time(20)
        yield b" "
    raise Hung("the connector waits forever for an answer that never ends")


@dataclass(frozen=True)
class Route:
    method: str
    pattern: re.Pattern[str]
    query: frozenset[str]
    optional: frozenset[str]
    host: str | None
    name: str


def route(
    method: str,
    path: str,
    *,
    query: Iterable[str] = (),
    optional: Iterable[str] = (),
    host: str | None = None,
) -> Callable[[Any], Any]:
    """Marks a handler. ``{name}`` is one path segment, ``{name:path}`` the rest."""
    parts = re.split(r"(\{\w+(?::path)?\})", path)
    pattern = "".join(
        re.escape(part)
        if not part.startswith("{")
        else f"(?P<{part[1:-6]}>.+)"
        if part.endswith(":path}")
        else f"(?P<{part[1:-1]}>[^/]+)"
        for part in parts
    )

    def mark(handler: Any) -> Any:
        found = Route(
            method,
            re.compile(pattern),
            frozenset(query),
            frozenset(optional),
            host,
            handler.__name__.lstrip("_"),
        )
        handler.routes = [*getattr(handler, "routes", []), found]
        return handler

    return mark


def routes_of(service: Any) -> list[tuple[Route, Any]]:
    found = [
        (entry, getattr(service, name))
        for name in dir(type(service))
        for entry in getattr(getattr(type(service), name), "routes", [])
    ]
    # ``project/search`` before ``project/{id}``.
    return sorted(found, key=lambda row: row[0].pattern.pattern.count("(?P<"))


def dispatch(table: list[tuple[Route, Any]], call: Call) -> Answer:
    """The documented handler of a call; anything else is refused."""
    path_known = False
    for entry, handler in table:
        match = entry.pattern.fullmatch(call.path)
        if match is None or (entry.host is not None and entry.host != call.host):
            continue
        path_known = True
        if entry.method != call.method:
            continue
        names = set(call.query)
        if missing := entry.query - names:
            raise UndocumentedCallError(f"lacks the parameters {sorted(missing)}")
        if unknown := names - entry.query - entry.optional:
            raise UndocumentedCallError(f"has unknown parameters {sorted(unknown)}")
        call.route = entry.name
        answer: Answer = handler(call, **match.groupdict())
        return answer
    raise UndocumentedCallError(
        "the method is not documented" if path_known else "the path is not documented"
    )


def check(condition: object, text: str) -> None:
    """A rule of the provider's documentation."""
    if not condition:
        raise UndocumentedCallError(text)


_CERTIFICATES = ssl.create_default_context()


def install(patch: pytest.MonkeyPatch) -> Internet:
    internet = Internet()

    def certificates(verify: Any = True, **_: Any) -> ssl.SSLContext:
        """Loaded once instead of per client, which is most of the time of a small test."""
        if verify is not True:
            internet.problems.append("a client does not check certificates")
        return _CERTIFICATES

    async def handle(_: httpx.AsyncHTTPTransport, request: httpx.Request) -> Answer:
        return await internet.handle(request)

    patch.setattr("httpx._transports.default.create_ssl_context", certificates)
    patch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", handle)
    return internet
