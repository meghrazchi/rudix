# ruff: noqa: I001
from tests.cov_http3_support import seed_principal

import json
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
from fastapi import HTTPException
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.datastructures import Headers

from app.domains.bots.services.adapters import BotAskEvent
from app.interfaces.http import bots as bots_http
from app.models.enums import OrganizationRole

pytest_plugins = ["tests.cov_http3_support"]


def _event(**kw: Any) -> BotAskEvent:
    base: dict[str, Any] = {
        "provider": "slack",
        "external_workspace_id": "T1",
        "external_user_id": "U1",
        "question": "q",
    }
    base.update(kw)
    return BotAskEvent(**base)


def _request(**headers: str) -> Any:
    return SimpleNamespace(headers=Headers(headers))


def test_async_processing_header_overrides() -> None:
    from app.core.config import settings

    assert bots_http._should_process_async(_request(**{"x-rudix-bot-sync": "yes"})) is False
    assert bots_http._should_process_async(_request(**{"x-rudix-bot-async": "TRUE"})) is True
    sync_wins = _request(**{"x-rudix-bot-sync": "1", "x-rudix-bot-async": "1"})
    assert bots_http._should_process_async(sync_wins) is False
    assert bots_http._should_process_async(_request()) is settings.bot_process_events_async


def test_ack_payload_per_provider() -> None:
    ack = bots_http._ack_payload
    with_url = ack(_event(response_url="https://hooks.example/resp"))
    assert with_url["response_type"] == "ephemeral"
    assert with_url["ok"] is True
    assert ack(_event()) == {"ok": True}
    teams = ack(_event(provider="teams"))
    assert teams["ok"] is True
    assert "searching the permitted sources" in str(teams["text"])
    assert ack(_event(provider="other")) == {"ok": True}


def test_events_without_workspace_or_user_identity_are_rejected() -> None:
    bots_http._validate_event(_event())
    for bad in (_event(external_workspace_id=""), _event(external_user_id="")):
        with pytest.raises(HTTPException) as exc:
            bots_http._validate_event(bad)
        assert exc.value.status_code == 400
        assert exc.value.detail["code"] == "invalid_bot_event"


@pytest.mark.asyncio
async def test_handshake_payload_is_returned_without_processing(
    db_session: AsyncSession,
) -> None:
    class _Adapter:
        provider = "slack"

        def verify_request(self, request: Any, raw_body: bytes) -> None:
            return None

        async def parse_event(self, request: Any, raw_body: bytes) -> dict[str, str]:
            return {"challenge": "abc123"}

    class _Request:
        async def body(self) -> bytes:
            return b"{}"

    response = await bots_http._handle_event(
        _Request(),  # type: ignore[arg-type]
        db_session,
        background_tasks=SimpleNamespace(),  # type: ignore[arg-type]
        adapter=_Adapter(),  # type: ignore[arg-type]
    )
    assert response.status_code == 200
    assert json.loads(response.body) == {"challenge": "abc123"}


@pytest.mark.asyncio
async def test_delivery_result_is_not_audited_without_an_installation(
    db_session: AsyncSession,
) -> None:
    result = await bots_http._record_delivery_result(
        db_session,
        installation=None,
        event=_event(),
        response=SimpleNamespace(),
        delivery=SimpleNamespace(),  # type: ignore[arg-type]
        request_id="rid",
    )
    assert result is None


@pytest.mark.asyncio
async def test_installation_scope_owned_by_another_org_is_a_conflict(
    cov_client: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, _, headers = await seed_principal(db_session, OrganizationRole.admin)

    async def foreign(*_a: Any, **_k: Any) -> Any:
        return SimpleNamespace(organization_id=uuid4())

    monkeypatch.setattr(bots_http._repository, "get_installation_by_external_scope", foreign)
    resp = await cov_client.post(
        "/api/v1/admin/bots/installations",
        headers=headers,
        json={
            "provider": "slack",
            "external_workspace_id": "T-foreign",
            "display_name": "Mine",
        },
    )
    assert resp.status_code == 409
    assert resp.json()["detail"] == "Bot workspace is already connected to another organization"
