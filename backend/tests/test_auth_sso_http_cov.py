# ruff: noqa: I001
"""SSO HTTP routes (discover, initiate, callback) — split out of test_auth_http_cov.py."""

from tests.cov_http3_support import seed_org  # sets env defaults first

import base64
from uuid import uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.interfaces.http import auth_sso
from app.models.org_sso_config import OrgSSOConfig
from app.models.organization import Organization
from app.models.usage import AuditLog
from app.models.user import User
from tests.saml_support import rsa_keys, signed_b64_for_config

pytest_plugins = ["tests.cov_http3_support"]


async def _audit_actions(db: AsyncSession) -> list[str]:
    rows = await db.execute(select(AuditLog.action))
    return [r[0] for r in rows.all()]


def test_domain_from_email_edge_inputs() -> None:
    assert auth_sso._domain_from_email("x@Y.COM") == "y.com"
    assert auth_sso._domain_from_email("x@") is None
    assert auth_sso._domain_from_email("nodomain") is None


# ----------------------------- SSO -------------------------------------------


def _saml_b64(config: OrgSSOConfig, email: str, display: str | None = None) -> str:
    """A response signed by the test IdP key that ``config`` trusts."""
    attributes = {"email": [email]}
    if display:
        attributes["displayName"] = [display]
    return signed_b64_for_config(config, email, attributes=attributes)


async def _sso_config(
    db: AsyncSession, org: Organization, *, sso_url: str | None = "https://idp.example.com/sso"
) -> OrgSSOConfig:
    config = OrgSSOConfig(
        organization_id=org.id,
        sso_type="saml",
        domain="cov-sso.example.com",
        enabled=True,
        idp_sso_url=sso_url,
        idp_entity_id="https://idp.example.com",
        sp_entity_id=f"https://localhost/auth/sso/{org.id}/metadata",
        sp_acs_url=f"http://localhost:8000/api/v1/auth/sso/{org.id}/callback",
        idp_certificate=rsa_keys().cert_pem,
    )
    db.add(config)
    await db.commit()
    return config


@pytest.mark.asyncio
async def test_sso_discover_without_valid_domain_and_disabled_config(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    r = await cov_client.post("/api/v1/auth/sso/discover", json={"email": "nodomain@"})
    assert r.status_code in (200, 422)
    if r.status_code == 200:
        assert r.json()["sso_enabled"] is False
        assert r.json()["domain"] is None


@pytest.mark.asyncio
async def test_sso_initiate_incomplete_config_returns_503(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    org = await seed_org(db_session)
    await _sso_config(db_session, org, sso_url=None)
    r = await cov_client.get(f"/api/v1/auth/sso/{org.id}/initiate", follow_redirects=False)
    assert r.status_code == 503
    assert "IdP SSO URL is missing" in r.json()["detail"]


@pytest.mark.asyncio
async def test_sso_callback_json_client_relay_state_and_failures(
    cov_client: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "app_auth_auto_provision_users", True)
    monkeypatch.setattr(settings, "sso_callback_token_in_url", False)
    org = await seed_org(db_session)
    config = await _sso_config(db_session, org)
    email = f"sso-{uuid4().hex[:6]}@cov-sso.example.com"
    relay = base64.urlsafe_b64encode(f"org={org.id}&next=/documents".encode()).decode()
    callback = f"/api/v1/auth/sso/{org.id}/callback"

    # API (JSON) clients receive the session payload instead of a redirect
    r = await cov_client.post(
        callback,
        data={"SAMLResponse": _saml_b64(config, email, "Sso Person"), "RelayState": relay},
        headers={"Accept": "application/json"},
    )
    assert r.status_code == 200, r.text
    assert r.json()["email"] == email
    assert r.json()["role"] == "member"
    user = (await db_session.execute(select(User).where(User.email == email))).scalar_one()
    assert user.display_name == "Sso Person"
    assert user.provisioned_by == "sso"
    assert user.email_verified_at is not None

    # Browser POST is redirected to the frontend with the decoded next path and no token
    r = await cov_client.post(
        callback,
        data={"SAMLResponse": _saml_b64(config, email), "RelayState": relay},
        follow_redirects=False,
    )
    assert r.status_code == 302
    location = r.headers["location"]
    assert "next=%2Fdocuments" in location
    assert "status=ok" in location
    assert "access_token=" not in location
    assert r.cookies.get("rudix_refresh_token")

    # undecodable RelayState falls back to /dashboard
    r = await cov_client.post(
        callback,
        data={"SAMLResponse": _saml_b64(config, email), "RelayState": "%%%not-base64"},
        follow_redirects=False,
    )
    assert r.status_code == 302
    assert "next=%2Fdashboard" in r.headers["location"]

    # unknown user + auto provisioning disabled
    monkeypatch.setattr(settings, "app_auth_auto_provision_users", False)
    r = await cov_client.post(
        callback, data={"SAMLResponse": _saml_b64(config, "ghost@cov-sso.example.com")}
    )
    assert r.status_code == 403
    assert "auto-provisioning is disabled" in r.json()["detail"]

    # an unsigned assertion is audited and rejected with the generic error
    r = await cov_client.post(callback, data={"SAMLResponse": base64.b64encode(b"<x/>").decode()})
    assert r.status_code == 400
    assert r.json()["detail"] == auth_sso.INVALID_SAML_RESPONSE
    assert "auth.sso.callback.failed" in await _audit_actions(db_session)
