"""Outbound request guard for URLs that admins or users control (1.0.0, C1, R10-04).

Webhook receivers and the Teams reply ``serviceUrl`` are URLs that someone other than the
operator chose; so is an organization model key's ``base_url`` (1.1.0, R11-09), which must
also be on ``MODEL_PROVIDER_ALLOWED_HOSTS`` and is checked and resolved when the key is set or
verified (target ``model_provider``). Before Rudix sends a request to one of them it:

* accepts only ``http`` or ``https`` (``https`` only where the caller asks), no user info,
  and only the default ports or an unprivileged port (1024 and above);
* resolves the host once and refuses the request when any resolved address is not a global
  unicast address (loopback, private, link-local and cloud metadata, carrier-grade NAT,
  unique-local, multicast, reserved, unspecified, and IPv4 addresses embedded in IPv4-mapped,
  NAT64, or 6to4 IPv6 addresses are all refused);
* connects to the checked address (the URL host is replaced by the address, the ``Host``
  header and TLS SNI keep the real name, so certificates are still verified against it),
  which closes the DNS rebinding window between the check and the connection;
* never follows redirects and ignores proxy environment variables.

Operator configuration (LLM and embedding base URLs, Langfuse, the OTLP endpoint, email
provider endpoints, external MCP servers from settings) is not user-controlled and does not
go through this guard. A refusal is counted in ``rudix_egress_guard_blocked_total{target,
reason}`` and logged without the URL.
"""

from __future__ import annotations

import asyncio
import ipaddress
import socket
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Literal
from urllib.parse import urlsplit

import httpx
from prometheus_client import Counter

from app.core.logging import get_logger
from app.core.metrics import registry

EgressTarget = Literal["webhook", "teams_reply", "model_provider", "langfuse", "connector"]
BlockReason = Literal["scheme", "host", "credentials", "port", "resolution", "address"]

EGRESS_GUARD_BLOCKED_TOTAL = Counter(
    "rudix_egress_guard_blocked_total",
    "Outbound requests to admin- or user-controlled URLs refused by the egress guard",
    ["target", "reason"],
    registry=registry,
)

_logger = get_logger("security.egress_guard")

_DEFAULT_PORTS = {"http": 80, "https": 443}
_MIN_UNPRIVILEGED_PORT = 1024
_NAT64_PREFIX = ipaddress.ip_network("64:ff9b::/96")
_NAT64_LOCAL_PREFIX = ipaddress.ip_network("64:ff9b:1::/48")
_SIX_TO_FOUR_PREFIX = ipaddress.ip_network("2002::/16")

Resolver = Callable[[str, int], Awaitable[list[str]]]


class EgressBlockedError(ValueError):
    """The URL is not an allowed outbound target. The message is safe to show."""

    def __init__(self, reason: BlockReason, message: str) -> None:
        super().__init__(message)
        self.reason: BlockReason = reason


@dataclass(frozen=True)
class CheckedTarget:
    """A checked URL: connect to ``address``, present ``host``."""

    scheme: str
    host: str
    port: int
    address: str
    path_and_query: str

    @property
    def host_header(self) -> str:
        name = f"[{self.host}]" if ":" in self.host else self.host
        return name if self.port == _DEFAULT_PORTS[self.scheme] else f"{name}:{self.port}"

    @property
    def pinned_url(self) -> str:
        literal = f"[{self.address}]" if ":" in self.address else self.address
        return f"{self.scheme}://{literal}:{self.port}{self.path_and_query}"


def _embedded_ipv4(ip: ipaddress.IPv6Address) -> ipaddress.IPv4Address | None:
    if ip.ipv4_mapped is not None:
        return ip.ipv4_mapped
    if ip in _NAT64_PREFIX or ip in _NAT64_LOCAL_PREFIX:
        return ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)
    if ip in _SIX_TO_FOUR_PREFIX:
        return ip.sixtofour
    return None


def is_public_address(address: str) -> bool:
    """True only for a global unicast address (IPv4, or IPv6 without a private IPv4 inside)."""
    try:
        ip = ipaddress.ip_address(address.split("%", 1)[0])
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address):
        embedded = _embedded_ipv4(ip)
        if embedded is not None:
            ip = embedded
    return bool(ip.is_global) and not ip.is_multicast and not ip.is_reserved


async def _system_resolver(host: str, port: int) -> list[str]:
    loop = asyncio.get_running_loop()
    infos = await loop.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    return [str(info[4][0]) for info in infos]


# Replaced in tests (the suite never resolves real names).
_resolver: Resolver = _system_resolver


def _block(target: EgressTarget, reason: BlockReason, message: str) -> EgressBlockedError:
    EGRESS_GUARD_BLOCKED_TOTAL.labels(target=target, reason=reason).inc()
    _logger.warning("egress_guard.blocked", target=target, reason=reason)
    return EgressBlockedError(reason, message)


def _parse(url: str, *, target: EgressTarget, require_https: bool) -> tuple[str, str, int, str]:
    try:
        parsed = urlsplit(url)
        port = parsed.port
    except ValueError as exc:
        raise _block(target, "host", "The URL is not valid.") from exc
    scheme = parsed.scheme.lower()
    allowed_schemes = {"https"} if require_https else {"http", "https"}
    if scheme not in allowed_schemes:
        raise _block(target, "scheme", "The URL must use " + " or ".join(sorted(allowed_schemes)))
    host = (parsed.hostname or "").strip().rstrip(".").lower()
    if not host:
        raise _block(target, "host", "The URL must include a host.")
    if parsed.username is not None or parsed.password is not None:
        raise _block(target, "credentials", "The URL must not contain credentials.")
    effective_port = port if port is not None else _DEFAULT_PORTS[scheme]
    if effective_port not in _DEFAULT_PORTS.values() and effective_port < _MIN_UNPRIVILEGED_PORT:
        raise _block(target, "port", "The URL port is not allowed.")
    path_and_query = parsed.path or "/"
    if parsed.query:
        path_and_query = f"{path_and_query}?{parsed.query}"
    return scheme, host, effective_port, path_and_query


def check_url_syntax(url: str, *, target: EgressTarget, require_https: bool = False) -> str:
    """Synchronous checks without DNS (for request validation); returns ``url``.

    A literal IP host must be public. Names are resolved and checked at send time.
    """
    _, host, _, _ = _parse(url, target=target, require_https=require_https)
    try:
        ipaddress.ip_address(host)
    except ValueError:
        if host == "localhost" or host.endswith(".localhost"):
            raise _block(target, "address", "The URL must point to a public host.") from None
        return url
    if not is_public_address(host):
        raise _block(target, "address", "The URL must point to a public host.")
    return url


async def resolve_checked_target(
    url: str, *, target: EgressTarget, require_https: bool = False
) -> CheckedTarget:
    """Parse, resolve, and check ``url``; raise :class:`EgressBlockedError` when refused."""
    scheme, host, port, path_and_query = _parse(url, target=target, require_https=require_https)
    try:
        addresses = await _resolver(host, port)
    except (OSError, UnicodeError, ValueError) as exc:
        raise _block(target, "resolution", "The URL host could not be resolved.") from exc
    if not addresses:
        raise _block(target, "resolution", "The URL host could not be resolved.")
    if not all(is_public_address(address) for address in addresses):
        raise _block(target, "address", "The URL must point to a public host.")
    return CheckedTarget(
        scheme=scheme,
        host=host,
        port=port,
        address=addresses[0].split("%", 1)[0],
        path_and_query=path_and_query,
    )


async def guarded_post(
    url: str,
    *,
    target: EgressTarget,
    timeout: float | httpx.Timeout,
    headers: dict[str, str] | None = None,
    content: bytes | None = None,
    json: Any = None,
    require_https: bool = False,
) -> httpx.Response:
    """POST to a checked, pinned address. Raises :class:`EgressBlockedError` or httpx errors."""
    checked = await resolve_checked_target(url, target=target, require_https=require_https)
    request_headers = dict(headers or {})
    request_headers["Host"] = checked.host_header
    body: dict[str, Any] = {"content": content} if content is not None else {"json": json}
    if checked.scheme == "https":
        # TLS: SNI and certificate verification use the real host name, not the address.
        body["extensions"] = {"sni_hostname": checked.host}
    async with httpx.AsyncClient(
        timeout=timeout, follow_redirects=False, trust_env=False
    ) as client:
        return await client.post(checked.pinned_url, headers=request_headers, **body)


__all__ = [
    "EGRESS_GUARD_BLOCKED_TOTAL",
    "CheckedTarget",
    "EgressBlockedError",
    "check_url_syntax",
    "guarded_post",
    "is_public_address",
    "resolve_checked_target",
]
