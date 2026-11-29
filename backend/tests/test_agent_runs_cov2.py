from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
from fastapi import HTTPException
from starlette.datastructures import Headers

import tests.cov_http_helpers  # noqa: F401  (sets required env before app imports)
from app.db import session as db_session_module
from app.interfaces.http import agent_runs as agent_runs_api
from tests.test_agent_runs_api_cov import RUNS, _approval, _login, _run, agent_runs_client

__all__ = ["agent_runs_client"]


def _request(state_rid: object = None, header: str | None = None) -> Any:
    state = SimpleNamespace() if state_rid is None else SimpleNamespace(request_id=state_rid)
    return SimpleNamespace(state=state, headers=Headers({"x-request-id": header} if header else {}))


def test_decision_reason_is_trimmed_and_blank_becomes_none() -> None:
    model = agent_runs_api.AgentApprovalDecisionRequest
    assert model(status="approved", reason=None).reason is None
    assert model(status="approved", reason="   ").reason is None
    assert model(status="approved", reason="  ok ").reason == "ok"


def test_request_id_prefers_state_then_header() -> None:
    helper = agent_runs_api._request_id_from_request
    assert helper(_request("rid-state", "rid-header")) == "rid-state"
    assert helper(_request("  ", "rid-header")) == "rid-header"
    assert helper(_request()) is None


def test_principal_and_approval_id_helpers() -> None:
    org, user = uuid4(), uuid4()
    good = SimpleNamespace(organization_id=str(org), user_id=str(user))
    assert agent_runs_api._org_and_user(good) == (org, user)  # type: ignore[arg-type]
    for principal, detail in (
        (SimpleNamespace(organization_id=None, user_id=str(user)), "No active organization"),
        (SimpleNamespace(organization_id="x", user_id=str(user)), "identity context is invalid"),
        (SimpleNamespace(organization_id=str(org), user_id="x"), "identity context is invalid"),
    ):
        with pytest.raises(HTTPException) as exc:
            agent_runs_api._org_and_user(principal)  # type: ignore[arg-type]
        assert exc.value.status_code == 403
        assert detail in exc.value.detail
    approval = uuid4()
    assert agent_runs_api._parse_approval_id(str(approval)) == approval
    with pytest.raises(HTTPException) as bad:
        agent_runs_api._parse_approval_id("nope")
    assert (bad.value.status_code, bad.value.detail) == (404, "Agent approval not found")


def test_stream_session_factory_returns_the_live_session_maker() -> None:
    assert agent_runs_api.stream_session_factory() is db_session_module.SessionLocal


@pytest.mark.asyncio
async def test_run_execution_http_errors_pass_through_untouched(
    agent_runs_client, db_session, monkeypatch
):
    _, _, _, headers = await _login(db_session)

    async def boom(**_kwargs: Any) -> None:
        raise HTTPException(status_code=418, detail="teapot")

    monkeypatch.setattr(agent_runs_api.run_submission, "worker_mode", lambda: False)
    monkeypatch.setattr(agent_runs_api.agent_runtime, "execute", boom)
    resp = await agent_runs_client.post(
        RUNS,
        headers=headers,
        json={"agentic_mode": True, "request": {"objective": "Do it", "mode": "answer"}},
    )
    assert resp.status_code == 418
    assert resp.json()["detail"] == "teapot"


@pytest.mark.asyncio
async def test_decision_survives_usage_write_failure_and_missing_row(
    agent_runs_client, db_session, monkeypatch
):
    user, org, _, headers = await _login(db_session)
    run = await _run(db_session, user, org, status="waiting_approval")
    approval = await _approval(db_session, user, org, run)
    url = f"{RUNS}/{run.id}/approvals/{approval.id}/decision"

    async def usage_down(*_a: Any, **_k: Any) -> None:
        raise RuntimeError("usage store down")

    monkeypatch.setattr(agent_runs_api.usage_repository, "create_usage_event", usage_down)
    ok = await agent_runs_client.post(url, headers=headers, json={"status": "changes_requested"})
    assert ok.status_code == 200
    assert ok.json()["status"] == "changes_requested"

    async def vanished(*_a: Any, **_k: Any) -> None:
        return None

    monkeypatch.setattr(agent_runs_api.agent_run_repository, "update_agent_approval", vanished)
    gone = await agent_runs_client.post(url, headers=headers, json={"status": "approved"})
    assert gone.status_code == 404
    assert gone.json()["detail"] == "Agent approval not found"

    monkeypatch.setattr(agent_runs_api.agent_run_repository, "append_approval_comment", vanished)
    comment = await agent_runs_client.post(
        f"{RUNS}/{run.id}/approvals/{approval.id}/comment", headers=headers, json={"comment": "x"}
    )
    assert comment.status_code == 404
    assert comment.json()["detail"] == "Agent approval not found"

    malformed = await agent_runs_client.post(
        f"{RUNS}/{run.id}/approvals/not-a-uuid/decision",
        headers=headers,
        json={"status": "approved"},
    )
    assert malformed.status_code == 404


@pytest.mark.asyncio
async def test_shared_trace_is_404_when_run_is_gone(agent_runs_client, db_session, monkeypatch):
    _, org, _, _ = await _login(db_session)

    async def resolve(*_a: Any, **_k: Any) -> Any:
        return SimpleNamespace(organization_id=org.id, agent_run_id=uuid4())

    monkeypatch.setattr(agent_runs_api.agent_trace_service, "resolve_share_token", resolve)
    resp = await agent_runs_client.get("/api/v1/agent/traces/shared/any-token")
    assert resp.status_code == 404
    assert resp.json()["detail"] == "Agent run not found"
