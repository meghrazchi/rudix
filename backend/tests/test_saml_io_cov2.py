"""SAML I/O helpers: IP classification, URL resolution failures, pinned connections."""

from __future__ import annotations

import http.client
import socket
from typing import Any

import pytest

from app.domains.sso.services import saml_io
from app.domains.sso.services.saml_io import OutboundTarget


@pytest.mark.parametrize(
    ("address", "expected"),
    [
        ("not-an-ip", False),
        ("8.8.8.8", True),
        ("10.0.0.1", False),
        ("fe80::1%eth0", False),
        ("::ffff:8.8.8.8", True),
        ("::ffff:10.0.0.1", False),
        ("224.0.0.1", False),
    ],
)
def test_is_public_ip(address: str, expected: bool) -> None:
    assert saml_io._is_public_ip(address) is expected


def test_parse_untrusted_xml_rejects_empty_parse_result(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(saml_io.etree, "fromstring", lambda *a, **k: None)
    with pytest.raises(ValueError, match="empty document"):
        saml_io.parse_untrusted_xml(b"<a/>")


def test_resolve_rejects_url_without_host() -> None:
    with pytest.raises(ValueError, match="must include a host"):
        saml_io.resolve_outbound_target("https:///metadata")


def test_resolve_wraps_lookup_errors_and_empty_answers(monkeypatch: pytest.MonkeyPatch) -> None:
    def failing(*_: Any, **__: Any) -> Any:
        raise socket.gaierror("nodename nor servname")

    monkeypatch.setattr(saml_io.socket, "getaddrinfo", failing)
    with pytest.raises(ValueError, match="Could not resolve IdP host"):
        saml_io.resolve_outbound_target("https://idp.example.com/meta")

    monkeypatch.setattr(saml_io.socket, "getaddrinfo", lambda *a, **k: [])
    with pytest.raises(ValueError, match="Could not resolve IdP host"):
        saml_io.resolve_outbound_target("https://idp.example.com/meta")


def test_resolve_rejects_invalid_port(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(saml_io.socket, "getaddrinfo", lambda *a, **k: [])
    with pytest.raises(ValueError, match="Could not resolve IdP host"):
        saml_io.resolve_outbound_target("https://idp.example.com:99999/meta")


def test_host_header_includes_non_default_port_and_brackets_ipv6() -> None:
    https = OutboundTarget("https", "idp.example.com", 443, "1.2.3.4", "/")
    custom = OutboundTarget("http", "idp.example.com", 8080, "1.2.3.4", "/")
    v6 = OutboundTarget("https", "::1", 8443, "::1", "/")
    assert https.host_header == "idp.example.com"
    assert custom.host_header == "idp.example.com:8080"
    assert v6.host_header == "[::1]:8443"


def test_connection_for_plain_http_pins_the_checked_ip() -> None:
    target = OutboundTarget("http", "idp.example.com", 8080, "203.0.113.5", "/m")
    connection = saml_io._connection_for(target, 3.0)
    assert type(connection) is http.client.HTTPConnection
    assert (connection.host, connection.port, connection.timeout) == ("203.0.113.5", 8080, 3.0)


def test_pinned_https_connection_wraps_socket_with_real_hostname(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    target = OutboundTarget("https", "idp.example.com", 443, "203.0.113.5", "/")
    connection = saml_io._connection_for(target, 4.0)
    assert isinstance(connection, saml_io._PinnedHTTPSConnection)
    assert connection.host == "203.0.113.5"

    created: list[tuple[Any, Any]] = []
    wrapped: list[tuple[Any, str]] = []
    raw = object()

    def fake_create(address: Any, timeout: Any) -> object:
        created.append((address, timeout))
        return raw

    class FakeContext:
        def wrap_socket(self, sock: Any, server_hostname: str) -> str:
            wrapped.append((sock, server_hostname))
            return "tls-socket"

    monkeypatch.setattr(saml_io.socket, "create_connection", fake_create)
    connection._tls_context = FakeContext()  # type: ignore[assignment]
    connection.connect()
    assert created == [(("203.0.113.5", 443), 4.0)]
    assert wrapped == [(raw, "idp.example.com")]
    assert connection.sock == "tls-socket"  # type: ignore[comparison-overlap]
