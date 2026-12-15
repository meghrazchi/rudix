"""Coverage for the chat WebSocket endpoint control flow (auth gates, commands, limits)."""

from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest
from fastapi import WebSocketDisconnect

import tests.cov_http_helpers  # noqa: F401  (sets required env before app imports)
from app.application.chat.ws_auth import WsAuthResult
from app.auth.models import AuthenticatedPrincipal
from app.core.config import settings
from app.interfaces.http import chat as chat_api


def _principal(roles: list[str] | None = None, user: str = "ws-user") -> AuthenticatedPrincipal:
    return AuthenticatedPrincipal(
        user_id=user,
        organization_id="org-1",
        roles=["member"] if roles is None else roles,
        auth_provider="test",
    )


class _FakeWebSocket:
    def __init__(self, incoming: list[str], *, linger: float = 0.05) -> None:
        self.sent: list[dict[str, Any]] = []
        self._incoming = list(incoming)
        self._linger = linger
        self.accepted = False
        self.closed: tuple[int, str] | None = None
        self.headers: dict[str, str] = {}
        self.client = None

    async def accept(self) -> None:
        self.accepted = True

    async def close(self, code: int = 1000, reason: str = "") -> None:
        self.closed = (code, reason)

    async def send_text(self, text: str) -> None:
        self.sent.append(json.loads(text))

    async def receive_text(self) -> str:
        await asyncio.sleep(0.01)  # let background tasks run between commands
        if self._incoming:
            return self._incoming.pop(0)
        await asyncio.sleep(self._linger)
        raise WebSocketDisconnect()

    def events(self) -> list[str]:
        return [e["event"] for e in self.sent]

    def error_codes(self) -> list[str]:
        return [e["safe_error_code"] for e in self.sent if e["event"] == "chat.error"]


def _msg(command: str, **extra: Any) -> str:
    return json.dumps({"command": command, **extra})


@pytest.fixture(autouse=True)
def _ws_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "feature_chat_websocket_enabled", True)
    monkeypatch.setattr(settings, "rate_limit_enabled", False)
    monkeypatch.setattr(settings, "ws_chat_connection_limit_backend", "memory")
    monkeypatch.setattr(chat_api, "_ws_connection_counts", {})


def _auth(monkeypatch: pytest.MonkeyPatch, principal: AuthenticatedPrincipal | None, **kw: Any):
    async def fake_auth(**_: Any) -> WsAuthResult:
        return WsAuthResult(principal=principal, method="ticket" if principal else None, **kw)

    monkeypatch.setattr(chat_api, "authenticate_ws_handshake", fake_auth)


async def _connect(ws: _FakeWebSocket) -> None:
    await chat_api.chat_websocket(ws, ticket="tkt")  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_disabled_feature_closes_with_4503(monkeypatch) -> None:
    monkeypatch.setattr(settings, "feature_chat_websocket_enabled", False)
    ws = _FakeWebSocket([])
    await _connect(ws)
    assert ws.closed == (4503, "WebSocket chat is not enabled")
    assert ws.accepted is False


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("failure", "reason"),
    [("missing_credentials", "Missing auth credentials"), ("bad_token", "Unauthorized")],
)
async def test_auth_failures_close_with_4401(monkeypatch, failure: str, reason: str) -> None:
    _auth(monkeypatch, None, failure=failure)
    ws = _FakeWebSocket([])
    await _connect(ws)
    assert ws.closed == (4401, reason)
    assert ws.accepted is False
    assert ws.sent == []


@pytest.mark.asyncio
async def test_unavailable_organization_closes_with_4403(monkeypatch) -> None:
    _auth(monkeypatch, None, failure="organization_unavailable")
    ws = _FakeWebSocket([])
    await _connect(ws)
    assert ws.closed == (4403, "Organization is read-only or importing")
    assert ws.accepted is False


@pytest.mark.asyncio
async def test_principal_without_allowed_role_is_rejected(monkeypatch) -> None:
    _auth(monkeypatch, _principal(roles=["developer"]))
    ws = _FakeWebSocket([])
    await _connect(ws)
    assert ws.closed == (4403, "Insufficient role")
    assert ws.accepted is False


@pytest.mark.asyncio
async def test_connection_cap_per_user(monkeypatch) -> None:
    monkeypatch.setattr(settings, "ws_chat_max_connections_per_user", 1)
    _auth(monkeypatch, _principal())
    monkeypatch.setattr(chat_api, "_ws_connection_counts", {"ws-user": 1})
    ws = _FakeWebSocket([])
    await _connect(ws)
    assert ws.closed == (4429, "Too many connections")
    assert ws.accepted is False
    # the rejected attempt must not leak a slot
    assert chat_api._ws_connection_counts["ws-user"] == 1


@pytest.mark.asyncio
async def test_invalid_and_noop_commands(monkeypatch) -> None:
    _auth(monkeypatch, _principal())
    ws = _FakeWebSocket(
        [
            "not json",
            json.dumps({"command": "totally.unknown"}),
            _msg("heartbeat.pong"),
            _msg("chat.cancel"),  # nothing running: silently ignored
        ]
    )
    await _connect(ws)
    assert ws.accepted is True
    assert ws.events()[0] == "connection.ready"
    assert ws.error_codes() == ["invalid_message", "invalid_message"]
    assert "chat.cancelled" not in ws.events()
    # sequences are strictly increasing across the connection
    seqs = [e["sequence"] for e in ws.sent]
    assert seqs == sorted(seqs) and len(set(seqs)) == len(seqs)
    # the connection slot is released on disconnect (the counter entry is dropped at zero)
    assert "ws-user" not in chat_api._ws_connection_counts


@pytest.mark.asyncio
async def test_second_start_while_running_is_rejected_and_cancel_works(monkeypatch) -> None:
    started: list[dict[str, Any]] = []

    async def slow_pipeline(**kwargs: Any) -> None:
        started.append(kwargs["payload"])
        await asyncio.sleep(30)

    monkeypatch.setattr(chat_api, "_run_ws_chat_pipeline", slow_pipeline)
    _auth(monkeypatch, _principal())
    ws = _FakeWebSocket(
        [
            _msg("chat.start", payload={"question": "first"}, request_id="r-1"),
            _msg("chat.start", payload={"question": "second"}),
            _msg("chat.resume", payload={"run_id": "x"}),
            _msg("chat.cancel"),
        ],
        linger=0.2,
    )
    await _connect(ws)
    assert started == [{"question": "first"}]
    assert ws.error_codes() == ["already_running", "already_running"]
    assert "chat.cancelled" in ws.events()
    assert "ws-user" not in chat_api._ws_connection_counts


@pytest.mark.asyncio
async def test_idle_timeout_ends_the_connection(monkeypatch) -> None:
    monkeypatch.setattr(settings, "ws_chat_idle_timeout_seconds", 0.05)
    _auth(monkeypatch, _principal())
    ws = _FakeWebSocket([], linger=5)
    await asyncio.wait_for(_connect(ws), timeout=3)
    assert ws.events() == ["connection.ready"]
    assert "ws-user" not in chat_api._ws_connection_counts
