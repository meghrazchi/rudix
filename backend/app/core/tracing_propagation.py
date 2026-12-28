"""First-party-only trace propagation for outbound httpx calls (0.9.0, D1).

With tracing on, the httpx instrumentation used to inject ``traceparent`` into every
outbound request, so LLM providers, webhook receivers, connectors, and email APIs learned
Rudix trace ids. Now only first-party hosts receive trace headers:
``TRACING_PROPAGATE_TO_HOSTS`` plus the hosts of ``API_BASE_URL``, ``QDRANT_URL`` and
``OBJECT_STORAGE_ENDPOINT``.

How (``opentelemetry-instrumentation-httpx`` 0.66b2): the instrumentation calls the request
hook *before* it injects the propagation headers, inside the client span. So the hook records
the request's host in a context variable, and :class:`FirstPartyPropagator` (the global
text-map propagator around the W3C one) reads and clears it in ``inject``: for a host that is
not first-party it injects nothing and removes ``traceparent``, ``tracestate`` and
``baggage`` from the carrier. Injections without a recorded host (Celery task headers) are
unchanged. The client span is still recorded for every host.
"""

from __future__ import annotations

from collections.abc import Iterable
from contextvars import ContextVar
from typing import Any
from urllib.parse import urlsplit

from opentelemetry.context import Context
from opentelemetry.propagators.textmap import (
    CarrierT,
    Setter,
    TextMapPropagator,
    default_setter,
)

TRACE_HEADERS: tuple[str, ...] = ("traceparent", "tracestate", "baggage")
_UNSET = ""
# Host of the outbound httpx request being instrumented; consumed by the next inject.
_outbound_host: ContextVar[str | None] = ContextVar("rudix_trace_outbound_host", default=None)


def _host_of(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    if "://" not in text:
        text = f"//{text}"
    host = urlsplit(text).hostname
    return host.lower() if host else None


def parse_hosts(raw: str) -> list[str]:
    """``TRACING_PROPAGATE_TO_HOSTS``: comma list of hosts, URLs, or ``.suffix`` entries."""
    hosts: list[str] = []
    for item in raw.split(","):
        entry = item.strip().lower()
        if not entry:
            continue
        if entry.startswith("."):
            normalised: str | None = entry.rstrip(".")
        else:
            normalised = _host_of(entry)
        if normalised and normalised not in hosts:
            hosts.append(normalised)
    return hosts


def first_party_hosts(config: Any) -> frozenset[str]:
    """The configured list plus the hosts of the internal service URLs in ``config``."""
    hosts = set(parse_hosts(str(getattr(config, "tracing_propagate_to_hosts", "") or "")))
    for name in ("api_base_url", "qdrant_url", "object_storage_endpoint"):
        host = _host_of(getattr(config, name, None))
        if host:
            hosts.add(host)
    return frozenset(hosts)


def is_first_party(host: str, allowed: Iterable[str]) -> bool:
    candidate = host.lower().rstrip(".")
    for entry in allowed:
        if entry.startswith("."):
            if candidate.endswith(entry) or candidate == entry[1:]:
                return True
        elif candidate == entry:
            return True
    return False


def _request_host(request: Any) -> str | None:
    url = getattr(request, "url", None)
    host = getattr(url, "host", None)
    if host is None and isinstance(url, tuple) and len(url) > 1:
        host = url[1]
    if isinstance(host, bytes):
        host = host.decode("ascii", "ignore")
    return host.lower() if isinstance(host, str) and host else None


def mark_outbound_request(_span: Any, request: Any) -> None:
    """httpx request hook (sync): remember the host for the inject that follows."""
    _outbound_host.set(_request_host(request) or _UNSET)


async def mark_outbound_request_async(span: Any, request: Any) -> None:
    """httpx request hook (async)."""
    mark_outbound_request(span, request)


def _remove(carrier: Any, name: str) -> None:
    try:
        for key in [k for k in list(carrier.keys()) if str(k).lower() == name]:
            del carrier[key]
    except (AttributeError, TypeError, KeyError):
        return


class FirstPartyPropagator(TextMapPropagator):
    """Wraps a propagator; injects only for first-party hosts of marked httpx requests."""

    def __init__(self, inner: TextMapPropagator, allowed: Iterable[str]) -> None:
        self.inner = inner
        self.allowed = frozenset(allowed)

    def extract(
        self,
        carrier: CarrierT,
        context: Context | None = None,
        getter: Any = None,
    ) -> Context:
        if getter is None:
            return self.inner.extract(carrier, context=context)
        return self.inner.extract(carrier, context=context, getter=getter)

    def inject(
        self,
        carrier: CarrierT,
        context: Context | None = None,
        setter: Setter[CarrierT] = default_setter,
    ) -> None:
        host = _outbound_host.get()
        if host is not None:
            _outbound_host.set(None)
            if not host or not is_first_party(host, self.allowed):
                for name in TRACE_HEADERS:
                    _remove(carrier, name)
                return
        self.inner.inject(carrier, context=context, setter=setter)

    @property
    def fields(self) -> set[str]:
        return set(self.inner.fields)
