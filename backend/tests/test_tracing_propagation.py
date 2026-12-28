"""Outbound trace headers only to first-party hosts (0.9.0, D1; 0.8.0 open point).

Tracing on with the in-memory exporter and the real httpx instrumentation. The
instrumentation wraps ``httpx.HTTPTransport.handle_request``, so the clients use a real
``HTTPTransport`` whose connection pool hands each request to an ``httpx.MockTransport``
handler that records the headers it received. No network.
"""

from __future__ import annotations

from types import SimpleNamespace

import httpcore
import httpx
import pytest
from opentelemetry import propagate
from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator
from tracing_support import tracing_session

from app.core import tracing_propagation as tp

ALLOWED = "collector.internal, .svc.cluster.local"
# Hosts that must never learn Rudix trace ids.
EXTERNAL_HOSTS = (
    "api.openai.com",  # LLM provider
    "hooks.customer.example",  # webhook receiver
    "acme.atlassian.net",  # connector
    "api.resend.com",  # email API
)


class _MockPool:
    """Stands in for the httpcore pool of an instrumented transport."""

    def __init__(self, mock: httpx.MockTransport) -> None:
        self.mock = mock

    def _call(self, req: httpcore.Request) -> httpcore.Response:
        url = req.url
        port = f":{url.port}" if url.port else ""
        request = httpx.Request(
            req.method.decode(),
            f"{url.scheme.decode()}://{url.host.decode()}{port}{url.target.decode()}",
            headers=req.headers,
        )
        response = self.mock.handle_request(request)
        return httpcore.Response(
            response.status_code, headers=response.headers.raw, content=response.read()
        )

    def handle_request(self, req: httpcore.Request) -> httpcore.Response:
        return self._call(req)

    async def handle_async_request(self, req: httpcore.Request) -> httpcore.Response:
        return self._call(req)

    def close(self) -> None:
        return None

    async def aclose(self) -> None:
        return None

    def __enter__(self) -> _MockPool:
        return self

    def __exit__(self, *_: object) -> None:
        return None

    async def __aenter__(self) -> _MockPool:
        return self

    async def __aexit__(self, *_: object) -> None:
        return None


def _mock(seen: dict[str, httpx.Headers]) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        seen[request.url.host] = request.headers
        return httpx.Response(200, json={"ok": True})

    return httpx.MockTransport(handler)


def _recording_transport(seen: dict[str, httpx.Headers]) -> httpx.HTTPTransport:
    transport = httpx.HTTPTransport()
    transport._pool = _MockPool(_mock(seen))  # type: ignore[assignment]
    return transport


def _recording_async_transport(seen: dict[str, httpx.Headers]) -> httpx.AsyncHTTPTransport:
    transport = httpx.AsyncHTTPTransport()
    transport._pool = _MockPool(_mock(seen))  # type: ignore[assignment]
    return transport


def _client_span_hosts(exporter: object) -> list[str]:
    spans = exporter.get_finished_spans()  # type: ignore[attr-defined]
    hosts: list[str] = []
    for span in spans:
        attrs = span.attributes or {}
        host = attrs.get("server.address") or attrs.get("net.peer.name")
        if host:
            hosts.append(str(host))
    return hosts


def test_sync_client_sends_traceparent_only_to_first_party_hosts() -> None:
    seen: dict[str, httpx.Headers] = {}
    with tracing_session(tracing_propagate_to_hosts=ALLOWED) as exporter:
        with httpx.Client(transport=_recording_transport(seen)) as client:
            for host in EXTERNAL_HOSTS:
                client.get(
                    f"https://{host}/v1/x",
                    headers={"traceparent": "00-" + "1" * 32 + "-" + "2" * 16 + "-01"},
                )
            client.get("https://collector.internal/v1/y")
            client.get("http://qdrant.rudix.svc.cluster.local:6333/collections")
        hosts = _client_span_hosts(exporter)
    for host in EXTERNAL_HOSTS:
        headers = seen[host]
        for name in tp.TRACE_HEADERS:
            assert name not in headers, (host, name)
    assert "traceparent" in seen["collector.internal"]
    assert "traceparent" in seen["qdrant.rudix.svc.cluster.local"]
    # Spans are still recorded for every host.
    for host in (*EXTERNAL_HOSTS, "collector.internal"):
        assert host in hosts, host


@pytest.mark.asyncio
async def test_async_client_and_derived_service_hosts() -> None:
    seen: dict[str, httpx.Headers] = {}
    with tracing_session(
        api_base_url="http://api.rudix.internal:8000",
        tracing_propagate_to_hosts="",
    ) as exporter:
        async with httpx.AsyncClient(transport=_recording_async_transport(seen)) as client:
            await client.get("https://api.openai.com/v1/chat")
            await client.get("http://api.rudix.internal:8000/api/v1/health")
        hosts = _client_span_hosts(exporter)
    assert "traceparent" not in seen["api.openai.com"]
    assert "traceparent" in seen["api.rudix.internal"]
    assert {"api.openai.com"} <= set(hosts)


def test_celery_style_inject_without_a_marked_request_is_unchanged() -> None:
    with tracing_session(tracing_propagate_to_hosts="") as _exporter:
        from opentelemetry import trace

        tracer = trace.get_tracer("test")
        with tracer.start_as_current_span("publish"):
            carrier: dict[str, str] = {}
            propagate.inject(carrier)
    assert "traceparent" in carrier


def test_first_party_hosts_and_matching() -> None:
    config = SimpleNamespace(
        tracing_propagate_to_hosts=" Collector.Internal ,https://ops.example:9000/x, .svc.local,,",
        api_base_url="https://api.rudix.example",
        qdrant_url="http://qdrant:6333",
        object_storage_endpoint="http://seaweedfs:9000",
    )
    hosts = tp.first_party_hosts(config)
    assert hosts == {
        "collector.internal",
        "ops.example",
        ".svc.local",
        "api.rudix.example",
        "qdrant",
        "seaweedfs",
    }
    assert tp.is_first_party("a.b.svc.local", hosts)
    assert tp.is_first_party("svc.local", hosts)
    assert tp.is_first_party("QDRANT", hosts)
    assert not tp.is_first_party("evil-svc.local.example", hosts)
    assert not tp.is_first_party("api.openai.com", hosts)
    assert tp.parse_hosts("") == []
    assert tp.first_party_hosts(SimpleNamespace()) == frozenset()


def test_propagator_wrapper_edges() -> None:
    wrapper = tp.FirstPartyPropagator(TraceContextTextMapPropagator(), {"ok.internal"})
    assert wrapper.fields == {"traceparent", "tracestate"}
    # A marked request without a host is treated as not first-party.
    tp.mark_outbound_request(None, SimpleNamespace(url=None))
    carrier = {"Traceparent": "x", "baggage": "k=v"}
    wrapper.inject(carrier)
    assert carrier == {}
    # Raw transport-level URL tuples carry the host as bytes.
    tp.mark_outbound_request(None, SimpleNamespace(url=(b"https", b"ok.internal", 443, b"/")))
    assert tp._outbound_host.get() == "ok.internal"
    tp._outbound_host.set(None)
    # A carrier that cannot be edited is left alone.
    tp.mark_outbound_request(None, SimpleNamespace(url=httpx.URL("https://x.example/")))
    wrapper.inject(object())  # type: ignore[arg-type]
    assert tp._outbound_host.get() is None
    context = wrapper.extract({"traceparent": "00-" + "a" * 32 + "-" + "b" * 16 + "-01"})
    assert context is not None
    getter_context = wrapper.extract({}, getter=None)
    assert getter_context is not None


@pytest.mark.asyncio
async def test_async_hook_marks_the_host() -> None:
    await tp.mark_outbound_request_async(None, SimpleNamespace(url=httpx.URL("https://h.io/")))
    assert tp._outbound_host.get() == "h.io"
    tp._outbound_host.set(None)


def test_setting_default_is_empty() -> None:
    from app.core.settings.tracing import TracingSettings

    assert TracingSettings().tracing_propagate_to_hosts == ""
