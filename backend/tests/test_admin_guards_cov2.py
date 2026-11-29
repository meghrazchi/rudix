# ruff: noqa: I001
from tests.cov_http3_support import seed_principal

import asyncio
import json
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.models import AuthenticatedPrincipal
from app.core.config import settings
from app.interfaces.http import admin_feature_flags, admin_source_health, chat as chat_api
from app.interfaces.http import model_provider_diagnostics as diagnostics
from app.models.enums import OrganizationRole
from app.models.usage import AuditLog
from app.application.chat.ws_auth import WsAuthResult

pytest_plugins = ["tests.cov_http3_support"]

FACTORY = "app.interfaces.http.model_provider_diagnostics.default_provider_factory"


class _FakeDb:
    async def commit(self) -> None:
        return None


def _request() -> Any:
    from starlette.datastructures import Headers

    return SimpleNamespace(state=SimpleNamespace(), headers=Headers({}))


@pytest.mark.asyncio
async def test_provider_probe_skips_audit_for_malformed_organization() -> None:
    provider = MagicMock()
    provider.complete = AsyncMock(return_value=MagicMock())
    principal = AuthenticatedPrincipal(
        user_id=str(uuid4()), organization_id="not-a-uuid", auth_provider="t"
    )
    with patch(f"{FACTORY}.get_chat_provider", return_value=provider):
        out = await diagnostics.test_provider_connection(
            diagnostics.TestProviderRequest(provider_key="chat"),
            _request(),
            principal,
            None,
            _FakeDb(),  # type: ignore[arg-type]
        )
    assert out.status == "ok"
    assert out.provider_key == "chat"


@pytest.mark.asyncio
async def test_provider_probe_audits_without_user_when_user_id_is_malformed(
    db_session: AsyncSession,
) -> None:
    _, org, _ = await seed_principal(db_session, OrganizationRole.admin)
    provider = MagicMock()
    provider.embed = AsyncMock(return_value=MagicMock())
    principal = AuthenticatedPrincipal(
        user_id="not-a-uuid", organization_id=str(org.id), auth_provider="t"
    )
    with patch(f"{FACTORY}.get_embedding_provider", return_value=provider):
        out = await diagnostics.test_provider_connection(
            diagnostics.TestProviderRequest(provider_key="embeddings"),
            _request(),
            principal,
            None,
            db_session,
        )
    assert out.status == "ok"
    row = (
        await db_session.execute(
            select(AuditLog).where(
                AuditLog.organization_id == org.id,
                AuditLog.action == diagnostics.PROVIDER_TEST_CONNECTION,
            )
        )
    ).scalar_one()
    assert row.user_id is None
    assert row.metadata_json["provider_key"] == "embeddings"


@pytest.mark.asyncio
async def test_feature_flag_service_value_errors_become_422(
    cov_client: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, _, headers = await seed_principal(db_session, OrganizationRole.admin)
    flag = sorted(admin_feature_flags.ALL_FLAG_NAMES)[0]

    async def boom(*_a: Any, **_k: Any) -> Any:
        raise ValueError("flag cannot be changed")

    monkeypatch.setattr(admin_feature_flags._feature_flag_service, "set_flag", boom)
    monkeypatch.setattr(admin_feature_flags._feature_flag_service, "clear_flag", boom)
    put = await cov_client.put(
        f"/api/v1/admin/feature-flags/{flag}", headers=headers, json={"enabled": True}
    )
    assert (put.status_code, put.json()["detail"]) == (422, "flag cannot be changed")
    delete = await cov_client.delete(f"/api/v1/admin/feature-flags/{flag}", headers=headers)
    assert (delete.status_code, delete.json()["detail"]) == (422, "flag cannot be changed")


@pytest.mark.asyncio
async def test_revoking_resource_grant_or_deny_with_malformed_id_is_404(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    _, _, headers = await seed_principal(db_session, OrganizationRole.admin)
    base = "/api/v1/admin/permissions"
    grant = await cov_client.delete(f"{base}/resource-grants/not-a-uuid", headers=headers)
    assert (grant.status_code, grant.json()["detail"]) == (404, "Grant not found")
    deny = await cov_client.delete(f"{base}/resource-denies/not-a-uuid", headers=headers)
    assert (deny.status_code, deny.json()["detail"]) == (404, "Deny not found")


@pytest.mark.asyncio
async def test_source_health_charts_and_error_detail_guards(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    _, _, headers = await seed_principal(db_session, OrganizationRole.admin)
    base = "/api/v1/admin/source-health"
    assert (await cov_client.get(f"{base}/charts", headers=headers)).status_code == 200

    sources = await cov_client.get(f"{base}/sources", headers=headers)
    assert sources.status_code == 200
    source_type = sorted(admin_source_health._VALID_SOURCE_TYPES)[0]
    bad_id = await cov_client.get(f"{base}/sources/{source_type}/not-a-uuid/error", headers=headers)
    assert bad_id.status_code == 422
    assert bad_id.json()["detail"] == "Invalid source_id format"
    missing = await cov_client.get(f"{base}/sources/{source_type}/{uuid4()}/error", headers=headers)
    assert missing.status_code == 404
    assert missing.json()["detail"] == "Source not found"


class _ExplodingWebSocket:
    """WebSocket whose sends and receives fail, like a socket closed mid-conversation."""

    def __init__(self) -> None:
        self.headers: dict[str, str] = {}
        self.client = None
        self.closed: tuple[int, str] | None = None

    async def accept(self) -> None:
        return None

    async def close(self, code: int = 1000, reason: str = "") -> None:
        self.closed = (code, reason)

    async def send_text(self, text: str) -> None:
        raise RuntimeError("socket gone")

    async def receive_text(self) -> str:
        await asyncio.sleep(0.01)
        raise RuntimeError("socket gone")


@pytest.mark.asyncio
async def test_ws_send_swallows_transport_errors() -> None:
    event = SimpleNamespace(to_json=lambda: json.dumps({"event": "x"}))
    await chat_api._ws_send(_ExplodingWebSocket(), event)  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_ws_loop_swallows_unexpected_receive_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "feature_chat_websocket_enabled", True)
    monkeypatch.setattr(settings, "rate_limit_enabled", False)
    monkeypatch.setattr(settings, "ws_chat_connection_limit_backend", "memory")
    monkeypatch.setattr(chat_api, "_ws_connection_counts", {})

    principal = AuthenticatedPrincipal(
        user_id="ws-user", organization_id="org-1", roles=["member"], auth_provider="test"
    )

    async def fake_auth(**_: Any) -> WsAuthResult:
        return WsAuthResult(principal=principal, method="ticket")

    monkeypatch.setattr(chat_api, "authenticate_ws_handshake", fake_auth)
    ws = _ExplodingWebSocket()
    await chat_api.chat_websocket(ws, ticket="tkt")  # type: ignore[arg-type]
    # the connection slot is released even though the loop died with an error
    assert chat_api._ws_connection_counts.get("ws-user", 0) == 0
