# ruff: noqa: I001
from tests.cov_http3_support import seed_principal, seed_user

from uuid import uuid4

import pytest
from fastapi import HTTPException
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.models import AuthenticatedPrincipal
from app.interfaces.http import quotas
from app.models.enums import OrganizationRole
from app.models.usage import AuditLog

pytest_plugins = ["tests.cov_http3_support"]

BASE = "/api/v1/admin/quotas"


def test_helper_guards() -> None:
    good = uuid4()

    def principal(org: str | None, user: str) -> AuthenticatedPrincipal:
        return AuthenticatedPrincipal(user_id=user, organization_id=org, auth_provider="t")

    assert quotas._org_id(principal(str(good), str(good))) == good
    for org, detail in ((None, "No active organization"), ("x", "Invalid organization")):
        with pytest.raises(HTTPException) as exc:
            quotas._org_id(principal(org, str(good)))
        assert exc.value.status_code == 403 and detail in exc.value.detail
    with pytest.raises(HTTPException) as exc:
        quotas._user_id(principal(str(good), "bad"))
    assert exc.value.status_code == 403 and exc.value.detail == "Invalid user context"


@pytest.mark.asyncio
async def test_policy_missing_returns_404_for_get_and_reset(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    _, _, headers = await seed_principal(db_session, OrganizationRole.admin)
    r = await cov_client.get(f"{BASE}/policy", headers=headers)
    assert r.status_code == 404
    assert r.json()["detail"] == "No quota policy configured for this organization"
    r = await cov_client.delete(f"{BASE}/policy", headers=headers)
    assert r.status_code == 404 and r.json()["detail"] == "No quota policy to reset"


@pytest.mark.asyncio
async def test_override_lifecycle_validation_and_isolation(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    owner, org, headers = await seed_principal(db_session, OrganizationRole.owner)
    _, _, other_headers = await seed_principal(db_session, OrganizationRole.owner)
    admin, admin_headers = await seed_user(db_session, org, OrganizationRole.admin)

    r = await cov_client.post(
        f"{BASE}/overrides",
        headers=headers,
        json={"quota_type": "questions", "hard_limit_override": 500, "reason": "Pilot launch"},
    )
    assert r.status_code == 201, r.text
    created = r.json()
    assert created["quota_type"] == "questions"
    assert created["hard_limit_override"] == 500
    assert created["target_user_id"] is None

    r = await cov_client.post(
        f"{BASE}/overrides",
        headers=headers,
        json={
            "quota_type": "uploads",
            "target_user_id": str(admin.id),
            "hard_limit_override": 5,
            "reason": "Per-user",
        },
    )
    assert r.status_code == 201 and r.json()["target_user_id"] == str(admin.id)

    r = await cov_client.post(
        f"{BASE}/overrides", headers=headers, json={"quota_type": "bogus", "reason": "x"}
    )
    assert r.status_code == 422 and "Invalid quota_type" in r.json()["detail"]
    r = await cov_client.post(
        f"{BASE}/overrides",
        headers=headers,
        json={"quota_type": "tokens", "target_user_id": "nope", "reason": "x"},
    )
    assert r.status_code == 422 and r.json()["detail"] == "Invalid target_user_id format"
    r = await cov_client.post(
        f"{BASE}/overrides", headers=headers, json={"quota_type": "tokens", "reason": ""}
    )
    assert r.status_code == 422

    # only owners may write overrides; admins can read them
    r = await cov_client.post(
        f"{BASE}/overrides", headers=admin_headers, json={"quota_type": "tokens", "reason": "x"}
    )
    assert r.status_code == 403
    r = await cov_client.get(f"{BASE}/overrides", headers=admin_headers)
    assert r.status_code == 200 and r.json()["total"] == 2
    assert (await cov_client.get(f"{BASE}/overrides", headers=other_headers)).json()["total"] == 0

    override_id = created["override_id"]
    assert (
        await cov_client.delete(f"{BASE}/overrides/{override_id}", headers=other_headers)
    ).status_code == 404
    assert (
        await cov_client.delete(f"{BASE}/overrides/{override_id}", headers=admin_headers)
    ).status_code == 403
    assert (
        await cov_client.delete(f"{BASE}/overrides/{override_id}", headers=headers)
    ).status_code == 204
    r = await cov_client.delete(f"{BASE}/overrides/{override_id}", headers=headers)
    assert r.status_code == 404 and r.json()["detail"] == "Override not found"
    assert (await cov_client.delete(f"{BASE}/overrides/bad", headers=headers)).status_code == 422

    actions = (await db_session.execute(select(AuditLog.action))).scalars().all()
    assert len([a for a in actions if "override" in a]) >= 3
    assert owner.id is not None
