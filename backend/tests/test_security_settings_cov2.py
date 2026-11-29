# ruff: noqa: I001
from tests.cov_http3_support import seed_principal

from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.datastructures import Headers

from app.auth.dependencies import get_current_principal
from app.auth.models import AuthenticatedPrincipal
from app.interfaces.http import security_settings
from app.main import app
from app.models.enums import OrganizationRole

pytest_plugins = ["tests.cov_http3_support"]

BASE = "/api/v1/security"


@pytest.fixture
def principal_override():
    def _set(principal: AuthenticatedPrincipal) -> None:
        app.dependency_overrides[get_current_principal] = lambda: principal

    yield _set
    app.dependency_overrides.pop(get_current_principal, None)


def _orgless_admin() -> AuthenticatedPrincipal:
    return AuthenticatedPrincipal(
        user_id=str(uuid4()),
        organization_id=None,
        roles=["owner", "admin"],
        # externally managed identities are exempt from step-up
        auth_provider="oidc",
    )


@pytest.mark.asyncio
async def test_principal_without_an_organization_gets_default_security_views(
    cov_client: AsyncClient, principal_override: Any
) -> None:
    principal_override(_orgless_admin())
    policy = await cov_client.get(f"{BASE}/login-policy")
    assert policy.status_code == 200
    assert policy.json()["sso_required"] is False
    assert policy.json()["mfa_required"] is False
    assert policy.json()["domain_allowlist"] == []

    patched = await cov_client.patch(f"{BASE}/login-policy", json={"sso_required": True})
    assert patched.status_code == 200
    assert patched.json()["sso_required"] is False

    events = await cov_client.get(f"{BASE}/audit-events")
    assert events.status_code == 200
    assert events.json() == {"items": [], "total": 0}


@pytest.mark.asyncio
async def test_audit_is_skipped_without_an_organization(db_session: AsyncSession) -> None:
    from sqlalchemy import func, select

    from app.models.usage import AuditLog

    before = await db_session.scalar(select(func.count()).select_from(AuditLog))
    request = SimpleNamespace(headers=Headers({}))
    await security_settings._audit_security(
        db_session,
        _orgless_admin(),
        request,  # type: ignore[arg-type]
        "security.test",
        {},
    )
    after = await db_session.scalar(select(func.count()).select_from(AuditLog))
    assert before == after


@pytest.mark.asyncio
async def test_change_password_for_a_missing_user_is_404(
    cov_client: AsyncClient, db_session: AsyncSession, principal_override: Any
) -> None:
    _, org, _ = await seed_principal(db_session, OrganizationRole.member)
    principal_override(
        AuthenticatedPrincipal(
            user_id=str(uuid4()),
            organization_id=str(org.id),
            roles=["member"],
            auth_provider="app",
        )
    )
    new_password = "Correct-Horse-Battery-9!"
    resp = await cov_client.post(
        f"{BASE}/change-password",
        json={
            "current_password": "whatever",
            "new_password": new_password,
            "confirm_new_password": new_password,
        },
    )
    assert resp.status_code == 404
    assert resp.json()["detail"] == "User not found."


@pytest.mark.asyncio
async def test_login_policy_update_conflicts_and_audits(
    cov_client: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    from sqlalchemy import select

    from app.domains.auth.services.login_policy import LoginPolicySnapshot, PolicyUpdateError
    from app.models.usage import AuditLog

    _, org, headers = await seed_principal(db_session, OrganizationRole.admin)

    async def refuse(*_a: Any, **_k: Any) -> Any:
        raise PolicyUpdateError("mfa_enrolment_required", "Enrol a factor first.")

    monkeypatch.setattr(security_settings, "update_mfa_policy", refuse)
    conflict = await cov_client.patch(
        f"{BASE}/login-policy", headers=headers, json={"mfa_required": True}
    )
    assert conflict.status_code == 409
    assert conflict.json()["detail"] == {
        "code": "mfa_enrolment_required",
        "message": "Enrol a factor first.",
    }

    snapshot = LoginPolicySnapshot(
        organization_id=org.id, mfa_required=True, mfa_grace_period_days=3
    )

    async def accept(*_a: Any, **_k: Any) -> Any:
        return snapshot, True

    monkeypatch.setattr(security_settings, "update_mfa_policy", accept)
    updated = await cov_client.patch(
        f"{BASE}/login-policy", headers=headers, json={"mfa_required": True}
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["mfa_required"] is True
    assert updated.json()["mfa_grace_period_days"] == 3
    audit = (
        await db_session.execute(
            select(AuditLog).where(
                AuditLog.organization_id == org.id,
                AuditLog.action == "security.login_policy.updated",
            )
        )
    ).scalar_one()
    assert audit.metadata_json["mfa_required"] is True


@pytest.mark.asyncio
async def test_change_password_rejects_external_accounts_and_policy_violations(
    cov_client: AsyncClient, db_session: AsyncSession, principal_override: Any
) -> None:
    user, org, _ = await seed_principal(db_session, OrganizationRole.member)
    weak = "password"

    principal_override(
        AuthenticatedPrincipal(
            user_id=str(user.id),
            organization_id=str(org.id),
            roles=["member"],
            auth_provider="oidc",
        )
    )
    external = await cov_client.post(
        f"{BASE}/change-password",
        json={"current_password": "x", "new_password": weak, "confirm_new_password": weak},
    )
    assert external.status_code == 422
    assert external.json()["detail"] == (
        "Password change is not available for externally managed accounts."
    )

    principal_override(
        AuthenticatedPrincipal(
            user_id=str(user.id), organization_id=str(org.id), roles=["member"], auth_provider="app"
        )
    )
    long_enough_but_weak = user.email
    rejected = await cov_client.post(
        f"{BASE}/change-password",
        json={
            "current_password": "x",
            "new_password": long_enough_but_weak,
            "confirm_new_password": long_enough_but_weak,
        },
    )
    assert rejected.status_code == 422
    detail = rejected.json()["detail"]
    assert detail["code"] == "password_policy_failed"
    assert "matches_email" in detail["violations"]
