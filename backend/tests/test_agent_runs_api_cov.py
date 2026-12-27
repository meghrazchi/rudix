"""Extra HTTP coverage for agent runs: list, cancel, approvals, trace and retention."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

import tests.cov_http_helpers  # noqa: F401  (sets required env before app imports)
from app.auth.token_codec import create_app_access_token
from app.core.config import settings
from app.interfaces.http import agent_runs as agent_runs_api
from app.models import AgentTraceShareToken
from app.models.enums import OrganizationRole
from tests import test_agent_runs_api as base

agent_runs_client = base.agent_runs_client
RUNS = "/api/v1/agent/runs"


async def _login(db: AsyncSession, role: OrganizationRole = OrganizationRole.admin):
    user, org, other = await base._seed_principal(db, role=role)
    token = create_app_access_token(
        subject=user.external_auth_id, organization_id=str(org.id), expires_in_seconds=600
    )
    return user, org, other, base._auth_headers(token=token, organization_id=str(org.id))


async def _run(db: AsyncSession, user, org, status: str = "running", objective: str = "Obj"):
    run = await agent_runs_api.agent_run_repository.create_agent_run(
        db,
        organization_id=org.id,
        user_id=user.id,
        status=status,
        surface="api",
        objective=objective,
    )
    await db.commit()
    return run


async def _approval(db: AsyncSession, user, org, run, status="pending", expires_at=None):
    approval = await agent_runs_api.agent_run_repository.create_agent_approval(
        db,
        organization_id=org.id,
        agent_run_id=run.id,
        status=status,
        requested_by_user_id=user.id,
        request_summary="Approve delete",
        request_payload={"tool_name": "documents.delete"},
        expires_at=expires_at,
    )
    await db.commit()
    return approval


@pytest.mark.asyncio
async def test_list_runs_filters_and_scopes_to_user(agent_runs_client, db_session):
    user, org, other, headers = await _login(db_session)
    r1 = await _run(db_session, user, org, status="completed", objective="First")
    await _run(db_session, user, org, status="running", objective="Second")
    other_user = await base._seed_user_for_org(db_session, organization=other)
    await _run(db_session, other_user, other, objective="Foreign")

    resp = await agent_runs_client.get(RUNS, headers=headers)
    assert resp.status_code == 200
    body = resp.json()
    assert body["total"] == 2
    assert {r["objective"] for r in body["runs"]} == {"First", "Second"}

    filtered = await agent_runs_client.get(
        RUNS, headers=headers, params={"status_filter": "completed"}
    )
    assert [r["run_id"] for r in filtered.json()["runs"]] == [str(r1.id)]

    clamped = await agent_runs_client.get(
        RUNS, headers=headers, params={"limit": 1000, "offset": -4}
    )
    assert clamped.json()["limit"] == 100
    assert clamped.json()["offset"] == 0


@pytest.mark.asyncio
async def test_feature_flag_disabled_returns_404(agent_runs_client, db_session, monkeypatch):
    _, _, _, headers = await _login(db_session)
    monkeypatch.setattr(settings, "feature_enable_agents", False)
    resp = await agent_runs_client.get(RUNS, headers=headers)
    assert resp.status_code == 404
    assert resp.json()["detail"]["code"] == "feature_not_available"
    resp = await agent_runs_client.get("/api/v1/admin/agent/trace-retention", headers=headers)
    assert resp.status_code == 404


@pytest.mark.asyncio
async def test_cancel_run_states(agent_runs_client, db_session):
    user, org, _other, headers = await _login(db_session)
    run = await _run(db_session, user, org, status="running")

    resp = await agent_runs_client.post(f"{RUNS}/{run.id}/cancel", headers=headers)
    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "cancelled"
    assert resp.json()["cancelled_at"] is not None

    again = await agent_runs_client.post(f"{RUNS}/{run.id}/cancel", headers=headers)
    assert again.status_code == 409
    assert again.json()["detail"]["code"] == "run_already_terminal"

    missing = await agent_runs_client.post(f"{RUNS}/{uuid4()}/cancel", headers=headers)
    assert missing.status_code == 404

    bad = await agent_runs_client.post(f"{RUNS}/not-a-uuid/cancel", headers=headers)
    assert bad.status_code in (404, 422)

    # a viewer may not cancel
    viewer_user = await base._seed_user_for_org(
        db_session, organization=org, role=OrganizationRole.viewer
    )
    vtoken = create_app_access_token(
        subject=viewer_user.external_auth_id, organization_id=str(org.id), expires_in_seconds=600
    )
    run2 = await _run(db_session, user, org, status="running")
    forbidden = await agent_runs_client.post(
        f"{RUNS}/{run2.id}/cancel",
        headers=base._auth_headers(token=vtoken, organization_id=str(org.id)),
    )
    assert forbidden.status_code == 403


@pytest.mark.asyncio
async def test_approval_queue_lists_org_only(agent_runs_client, db_session):
    user, org, other, headers = await _login(db_session)
    run = await _run(db_session, user, org, status="waiting_approval", objective="Needs OK")
    approval = await _approval(db_session, user, org, run)
    other_user = await base._seed_user_for_org(db_session, organization=other)
    other_run = await _run(db_session, other_user, other, status="waiting_approval")
    await _approval(db_session, other_user, other, other_run)

    resp = await agent_runs_client.get("/api/v1/agent/approvals", headers=headers)
    assert resp.status_code == 200
    body = resp.json()
    assert body["total"] == 1
    assert body["approvals"][0]["approval_id"] == str(approval.id)
    assert body["approvals"][0]["run_objective"] == "Needs OK"

    none = await agent_runs_client.get(
        "/api/v1/agent/approvals", headers=headers, params={"status_filter": "approved"}
    )
    assert none.json()["total"] == 0


@pytest.mark.asyncio
async def test_decision_branches(agent_runs_client, db_session):
    user, org, _other, headers = await _login(db_session)

    def url(run, approval):
        return f"{RUNS}/{run.id}/approvals/{approval.id}/decision"

    # rejected -> run fails with the reason surfaced
    run = await _run(db_session, user, org, status="waiting_approval")
    approval = await _approval(db_session, user, org, run)
    resp = await agent_runs_client.post(
        url(run, approval), headers=headers, json={"status": "rejected", "reason": " too risky "}
    )
    assert resp.status_code == 200
    assert resp.json()["status"] == "rejected"
    assert resp.json()["decision_reason"] == "too risky"
    await db_session.refresh(run)
    assert run.status == "failed"
    assert run.error_message == "Approval rejected: too risky"

    # already decided -> conflict
    resp = await agent_runs_client.post(
        url(run, approval), headers=headers, json={"status": "approved"}
    )
    assert resp.status_code == 409
    assert resp.json()["detail"]["code"] == "approval_not_actionable"

    # approved, but the run has no stored request to continue with
    run2 = await _run(db_session, user, org, status="waiting_approval")
    approval2 = await _approval(db_session, user, org, run2)
    resp = await agent_runs_client.post(
        url(run2, approval2), headers=headers, json={"status": "approved"}
    )
    assert resp.status_code == 200
    await db_session.refresh(run2)
    assert run2.status == "failed"
    assert run2.error_details_json["code"] == "run_not_resumable"

    # changes_requested keeps run waiting and can be decided again
    run3 = await _run(db_session, user, org, status="waiting_approval")
    approval3 = await _approval(db_session, user, org, run3)
    resp = await agent_runs_client.post(
        url(run3, approval3),
        headers=headers,
        json={"status": "changes_requested", "reason": "add context"},
    )
    assert resp.status_code == 200
    assert resp.json()["status"] == "changes_requested"
    await db_session.refresh(run3)
    assert run3.status == "waiting_approval"

    # expired approvals are flagged and reject the decision
    run4 = await _run(db_session, user, org, status="waiting_approval")
    stale = await _approval(
        db_session, user, org, run4, expires_at=datetime.now(UTC) - timedelta(minutes=5)
    )
    resp = await agent_runs_client.post(
        url(run4, stale), headers=headers, json={"status": "approved"}
    )
    assert resp.status_code == 409
    assert resp.json()["detail"]["code"] == "approval_expired"

    # not found variants and validation
    resp = await agent_runs_client.post(
        f"{RUNS}/{uuid4()}/approvals/{uuid4()}/decision",
        headers=headers,
        json={"status": "approved"},
    )
    assert resp.status_code == 404
    resp = await agent_runs_client.post(
        f"{RUNS}/{run.id}/approvals/{uuid4()}/decision",
        headers=headers,
        json={"status": "approved"},
    )
    assert resp.status_code == 404
    assert resp.json()["detail"] == "Agent approval not found"
    resp = await agent_runs_client.post(
        url(run3, approval3), headers=headers, json={"status": "maybe"}
    )
    assert resp.status_code == 422


@pytest.mark.asyncio
async def test_decision_requires_admin_and_org_isolation(agent_runs_client, db_session):
    user, org, other, _headers = await _login(db_session)
    run = await _run(db_session, user, org, status="waiting_approval")
    approval = await _approval(db_session, user, org, run)

    other_admin = await base._seed_user_for_org(
        db_session, organization=other, role=OrganizationRole.admin
    )
    otoken = create_app_access_token(
        subject=other_admin.external_auth_id, organization_id=str(other.id), expires_in_seconds=600
    )
    resp = await agent_runs_client.post(
        f"{RUNS}/{run.id}/approvals/{approval.id}/decision",
        headers=base._auth_headers(token=otoken, organization_id=str(other.id)),
        json={"status": "approved"},
    )
    assert resp.status_code == 404

    member = await base._seed_user_for_org(db_session, organization=org)
    mtoken = create_app_access_token(
        subject=member.external_auth_id, organization_id=str(org.id), expires_in_seconds=600
    )
    resp = await agent_runs_client.post(
        f"{RUNS}/{run.id}/approvals/{approval.id}/decision",
        headers=base._auth_headers(token=mtoken, organization_id=str(org.id)),
        json={"status": "approved"},
    )
    assert resp.status_code == 403


@pytest.mark.asyncio
async def test_create_approval_transitions_run_and_validates(agent_runs_client, db_session):
    user, org, _, headers = await _login(db_session)
    run = await _run(db_session, user, org, status="running")

    resp = await agent_runs_client.post(
        f"{RUNS}/{run.id}/approvals",
        headers=headers,
        json={
            "request_summary": "Delete doc",
            "request_payload": {"tool": "documents.delete"},
            "expires_in_seconds": 600,
            "agent_step_id": str(uuid4()),
            "tool_call_id": str(uuid4()),
        },
    )
    # FK on step/tool call may reject unknown ids on strict backends; SQLite does not.
    assert resp.status_code == 201, resp.text
    assert resp.json()["status"] == "pending"
    assert resp.json()["expires_at"] is not None
    await db_session.refresh(run)
    assert run.status == "waiting_approval"

    bad_step = await agent_runs_client.post(
        f"{RUNS}/{run.id}/approvals", headers=headers, json={"agent_step_id": "zzz"}
    )
    assert bad_step.status_code == 422 and bad_step.json()["detail"] == "Invalid agent_step_id"
    bad_call = await agent_runs_client.post(
        f"{RUNS}/{run.id}/approvals", headers=headers, json={"tool_call_id": "zzz"}
    )
    assert bad_call.status_code == 422 and bad_call.json()["detail"] == "Invalid tool_call_id"

    done = await _run(db_session, user, org, status="completed")
    resp = await agent_runs_client.post(f"{RUNS}/{done.id}/approvals", headers=headers, json={})
    assert resp.status_code == 409
    assert resp.json()["detail"]["code"] == "run_not_active"

    resp = await agent_runs_client.post(f"{RUNS}/{uuid4()}/approvals", headers=headers, json={})
    assert resp.status_code == 404


@pytest.mark.asyncio
async def test_comment_on_approval(agent_runs_client, db_session):
    user, org, _, headers = await _login(db_session)
    run = await _run(db_session, user, org, status="waiting_approval")
    approval = await _approval(db_session, user, org, run)
    url = f"{RUNS}/{run.id}/approvals/{approval.id}/comment"

    resp = await agent_runs_client.post(url, headers=headers, json={"comment": "  looks ok  "})
    assert resp.status_code == 200, resp.text
    assert resp.json()["approval_id"] == str(approval.id)
    assert resp.json()["status"] == "pending"

    blank = await agent_runs_client.post(url, headers=headers, json={"comment": "   "})
    assert blank.status_code == 422

    missing = await agent_runs_client.post(
        f"{RUNS}/{run.id}/approvals/{uuid4()}/comment", headers=headers, json={"comment": "x"}
    )
    assert missing.status_code == 404

    await agent_runs_client.post(
        f"{RUNS}/{run.id}/approvals/{approval.id}/decision",
        headers=headers,
        json={"status": "rejected"},
    )
    closed = await agent_runs_client.post(url, headers=headers, json={"comment": "late"})
    assert closed.status_code == 409
    assert closed.json()["detail"]["code"] == "approval_not_commentable"


@pytest.mark.asyncio
async def test_trace_export_share_and_public_access(agent_runs_client, db_session):
    user, org, other, headers = await _login(db_session)
    run = await _run(db_session, user, org, status="completed", objective="Trace me")

    trace = await agent_runs_client.get(f"{RUNS}/{run.id}/trace", headers=headers)
    assert trace.status_code == 200, trace.text
    export = await agent_runs_client.get(f"{RUNS}/{run.id}/trace/export", headers=headers)
    assert export.status_code == 200, export.text

    for suffix in ("trace", "trace/export"):
        r = await agent_runs_client.get(f"{RUNS}/{uuid4()}/{suffix}", headers=headers)
        assert r.status_code == 404
        assert r.json()["detail"] == "Agent run not found"

    share = await agent_runs_client.post(
        f"{RUNS}/{run.id}/trace/share",
        headers=headers,
        json={"label": "for support", "expires_in_hours": 2},
    )
    assert share.status_code == 200, share.text
    data = share.json()
    assert data["label"] == "for support"
    assert data["share_url"].endswith(f"/agent/traces/shared/{data['token']}")

    # SQLite returns naive datetimes, which the expiry comparison cannot handle (Postgres
    # returns aware values). Drop the expiry on the stored token for this lookup.
    stored = await db_session.get(AgentTraceShareToken, UUID(data["token_id"]))
    stored.expires_at = None
    await db_session.commit()

    public = await agent_runs_client.get(f"/api/v1/agent/traces/shared/{data['token']}")
    assert public.status_code == 200, public.text
    assert public.json()["shared_via_token"] is True
    assert "Authorization" not in str(public.request.headers)

    invalid = await agent_runs_client.get("/api/v1/agent/traces/shared/not-a-real-token")
    assert invalid.status_code == 404
    assert invalid.json()["detail"]["code"] == "trace_not_found"

    missing = await agent_runs_client.post(
        f"{RUNS}/{uuid4()}/trace/share", headers=headers, json={}
    )
    assert missing.status_code == 404

    # another organization cannot read or share this trace
    other_admin = await base._seed_user_for_org(
        db_session, organization=other, role=OrganizationRole.admin
    )
    otoken = create_app_access_token(
        subject=other_admin.external_auth_id, organization_id=str(other.id), expires_in_seconds=600
    )
    oh = base._auth_headers(token=otoken, organization_id=str(other.id))
    assert (await agent_runs_client.get(f"{RUNS}/{run.id}/trace", headers=oh)).status_code == 404
    shared = await agent_runs_client.post(f"{RUNS}/{run.id}/trace/share", headers=oh, json={})
    assert shared.status_code == 404


@pytest.mark.asyncio
async def test_trace_retention_policy_roundtrip(agent_runs_client, db_session):
    _, org, _, headers = await _login(db_session)
    url = "/api/v1/admin/agent/trace-retention"

    default = await agent_runs_client.get(url, headers=headers)
    assert default.status_code == 200
    assert default.json()["organization_id"] == str(org.id)
    assert default.json()["retain_days"] == 90
    assert default.json()["is_default"] is True

    upd = await agent_runs_client.patch(
        url, headers=headers, json={"retain_days": 30, "redact_prompts": True}
    )
    assert upd.status_code == 200, upd.text
    assert upd.json()["retain_days"] == 30
    assert upd.json()["redact_prompts"] is True
    assert upd.json()["is_default"] is False

    again = await agent_runs_client.get(url, headers=headers)
    assert again.json()["retain_days"] == 30

    invalid = await agent_runs_client.patch(url, headers=headers, json={"retain_days": 0})
    assert invalid.status_code == 422

    member = await base._seed_user_for_org(db_session, organization=org)
    mtoken = create_app_access_token(
        subject=member.external_auth_id, organization_id=str(org.id), expires_in_seconds=600
    )
    forbidden = await agent_runs_client.patch(
        url,
        headers=base._auth_headers(token=mtoken, organization_id=str(org.id)),
        json={"retain_days": 10},
    )
    assert forbidden.status_code == 403
