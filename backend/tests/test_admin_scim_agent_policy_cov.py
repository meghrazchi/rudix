# ruff: noqa: I001
from tests.cov_http3_support import seed_principal, seed_user

from uuid import uuid4

import pytest
from fastapi import HTTPException
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.models import AuthenticatedPrincipal
from app.domains.scim.services import domain_verification_service as dvs
from app.interfaces.http import admin_agent_policy as agent_policy
from app.models.enums import OrganizationRole
from app.models.usage import AuditLog

pytest_plugins = ["tests.cov_http3_support"]

SCIM = "/api/v1/admin/scim"
POLICY = "/api/v1/admin"


def test_agent_policy_principal_guard() -> None:
    good = uuid4()

    def principal(org: str | None, user: str) -> AuthenticatedPrincipal:
        return AuthenticatedPrincipal(user_id=user, organization_id=org, auth_provider="t")

    assert agent_policy._org_and_user(principal(str(good), str(good))) == (good, good)
    for bad, detail in (
        (principal(None, str(good)), "No active organization"),
        (principal("x", str(good)), "identity context is invalid"),
        (principal(str(good), "y"), "identity context is invalid"),
    ):
        with pytest.raises(HTTPException) as exc:
            agent_policy._org_and_user(bad)
        assert exc.value.status_code == 403 and detail in exc.value.detail


@pytest.mark.asyncio
async def test_agent_policy_blank_tool_name_and_unknown_run(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    _, org, headers = await seed_principal(db_session, OrganizationRole.admin)

    r = await cov_client.put(
        f"{POLICY}/agent-policy/tools/%20", headers=headers, json={"enabled": False}
    )
    assert r.status_code == 422
    assert r.json()["detail"] == "tool_name must not be blank"

    for run_id in ("not-a-uuid", str(uuid4())):
        r = await cov_client.get(
            f"{POLICY}/agent-policy/runs/{run_id}/effective-policy", headers=headers
        )
        assert r.status_code == 404
        assert r.json()["detail"] == "Agent run not found"

    _, member_headers = await seed_user(db_session, org, OrganizationRole.member)
    r = await cov_client.get(f"{POLICY}/agent-policy", headers=member_headers)
    assert r.status_code == 403
    r = await cov_client.get(f"{POLICY}/agent-policy", headers=headers)
    assert r.status_code == 200


@pytest.mark.asyncio
async def test_scim_domain_verification_check_and_delete(
    cov_client: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, org, headers = await seed_principal(db_session, OrganizationRole.owner)
    _, _, other_headers = await seed_principal(db_session, OrganizationRole.owner)
    _, admin_headers = await seed_user(db_session, org, OrganizationRole.admin)

    r = await cov_client.post(
        f"{SCIM}/domains", headers=headers, json={"domain": "example-corp.test"}
    )
    assert r.status_code == 201, r.text
    vid = r.json()["id"]

    results = iter([(False, "TXT record not found"), (True, "ok")])
    monkeypatch.setattr(dvs, "_check_dns_txt", lambda domain, token: next(results))

    r = await cov_client.post(f"{SCIM}/domains/{vid}/check", headers=headers)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "failed"
    assert r.json()["failure_reason"] == "TXT record not found"
    assert r.json()["verified_at"] is None

    r = await cov_client.post(f"{SCIM}/domains/{vid}/check", headers=headers)
    assert r.json()["status"] == "verified"
    assert r.json()["verified_at"] is not None
    assert r.json()["failure_reason"] is None

    # unknown, malformed and foreign verification ids are all 404
    for target, caller in (
        (str(uuid4()), headers),
        ("junk", headers),
        (vid, other_headers),
    ):
        r = await cov_client.post(f"{SCIM}/domains/{target}/check", headers=caller)
        assert r.status_code == 404
        r = await cov_client.delete(f"{SCIM}/domains/{target}", headers=caller)
        assert r.status_code == 404
    # admins (non-owners) cannot manage domain verification
    assert (
        await cov_client.post(f"{SCIM}/domains/{vid}/check", headers=admin_headers)
    ).status_code == 403
    assert (
        await cov_client.delete(f"{SCIM}/domains/{vid}", headers=admin_headers)
    ).status_code == 403

    assert (await cov_client.delete(f"{SCIM}/domains/{vid}", headers=headers)).status_code == 204
    assert (await cov_client.delete(f"{SCIM}/domains/{vid}", headers=headers)).status_code == 404

    actions = (await db_session.execute(select(AuditLog.action))).scalars().all()
    assert actions.count("admin.scim.domain_verification.checked") == 2
    assert "admin.scim.domain_verification.initiated" in actions
