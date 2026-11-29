"""SSO callback security over HTTP (R09-10, 0.9.0).

Request correlation, replay, generic errors with audit detail, certificate checks, RelayState,
the redirect without a token, SSO session properties, and cross-organisation rejection.
"""

from __future__ import annotations

import base64
import urllib.parse
import zlib
from collections.abc import AsyncIterator
from typing import Any
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient, Response
from lxml import etree
from pydantic import SecretStr, ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from test_config import valid_settings_kwargs

from app.auth.factory import get_auth_provider
from app.core.config import AuthProvider, Environment, Settings, settings
from app.core.metrics import registry
from app.db.session import get_db_session
from app.db.tenant_context import bind_session_tenant
from app.domains.sso.services.sso_service import _build_authn_request, _parse_saml_metadata
from app.interfaces.http.auth_sso import next_path_from_relay_state, safe_next_path
from app.main import app
from app.models.auth_one_time_token import AuthOneTimeToken
from app.models.auth_session import AuthRefreshSession
from app.models.enums import OrganizationRole
from app.models.org_sso_config import OrgSSOConfig
from app.models.organization import Organization
from app.models.organization_member import OrganizationMember
from app.models.usage import AuditLog
from app.models.user import User
from tests.mfa_support import require_mfa
from tests.saml_support import (
    params_for_config,
    rsa_keys,
    seed_sso_config,
    signed_b64_for_config,
    signed_response,
    to_b64,
)

API = "/api/v1"
FORM = {"content-type": "application/x-www-form-urlencoded"}


@pytest_asyncio.fixture
async def client(
    monkeypatch: pytest.MonkeyPatch, db_session: AsyncSession
) -> AsyncIterator[AsyncClient]:
    for name, value in {
        "auth_provider": AuthProvider.app,
        "app_auth_secret": SecretStr("test-secret-sso-security"),
        "app_auth_issuer": "rudix-test",
        "app_auth_audience": "rudix-test-audience",
        "app_auth_auto_provision_users": True,
        "rate_limit_enabled": False,
        "metrics_enabled": True,
    }.items():
        monkeypatch.setattr(settings, name, value)
    get_auth_provider.cache_clear()

    async def _override() -> AsyncIterator[AsyncSession]:
        db_session.info.pop("enforce_tenant_guard", None)
        bind_session_tenant(db_session, None)
        yield db_session

    app.dependency_overrides[get_db_session] = _override
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as c:
        yield c
    app.dependency_overrides.clear()
    get_auth_provider.cache_clear()


async def _seed_org(db_session: AsyncSession) -> Organization:
    org = Organization(name=f"SSO {uuid4().hex[:6]}", slug=f"sso-sec-{uuid4().hex[:8]}")
    db_session.add(org)
    await db_session.commit()
    return org


async def _seed_user(
    db_session: AsyncSession, org: Organization, *, member: bool = True, active: bool = True
) -> User:
    user = User(
        organization_id=org.id,
        external_auth_id=f"sso-sec-{uuid4().hex[:8]}",
        email=f"user-{uuid4().hex[:8]}@corp.example",
        display_name="SSO User",
        is_active=active,
    )
    db_session.add(user)
    await db_session.flush()
    if member:
        db_session.add(
            OrganizationMember(
                organization_id=org.id, user_id=user.id, role=OrganizationRole.member.value
            )
        )
    await db_session.commit()
    return user


async def _setup(db_session: AsyncSession, **kwargs: Any) -> tuple[Organization, OrgSSOConfig]:
    org = await _seed_org(db_session)
    return org, await seed_sso_config(db_session, org.id, **kwargs)


async def _post(
    client: AsyncClient, org_id: UUID, saml_b64: str, relay_state: str | None = None
) -> Response:
    data = {"SAMLResponse": saml_b64}
    if relay_state is not None:
        data["RelayState"] = relay_state
    return await client.post(f"{API}/auth/sso/{org_id}/callback", data=data)


async def _initiate(client: AsyncClient, org_id: UUID, next_path: str = "/chat") -> tuple[str, str]:
    """Start SP-initiated sign-in; return ``(request_id, relay_state)`` from the redirect."""
    response = await client.get(
        f"{API}/auth/sso/{org_id}/initiate", params={"next": next_path}, follow_redirects=False
    )
    assert response.status_code == 302, response.text
    query = urllib.parse.parse_qs(urllib.parse.urlsplit(response.headers["location"]).query)
    xml = zlib.decompress(base64.b64decode(query["SAMLRequest"][0]), -15)
    request = etree.fromstring(xml)
    return request.get("ID"), query["RelayState"][0]


async def _audits(db_session: AsyncSession, org_id: UUID, action: str) -> list[AuditLog]:
    result = await db_session.execute(
        select(AuditLog)
        .where(AuditLog.organization_id == org_id, AuditLog.action == action)
        .order_by(AuditLog.created_at)
    )
    return list(result.scalars().all())


def _metric(result: str, reason: str) -> float:
    value = registry.get_sample_value(
        "rudix_auth_sso_events_total", {"result": result, "reason": reason}
    )
    return float(value or 0.0)


async def _assert_rejected(
    response: Response, db_session: AsyncSession, org_id: UUID, reason: str
) -> None:
    assert response.status_code == 400, response.text
    assert response.json()["detail"]["code"] == "invalid_saml_response"
    assert reason not in response.text
    audits = await _audits(db_session, org_id, "auth.sso.callback.failed")
    assert audits, "a failed callback is audited"
    metadata = audits[-1].metadata_json
    assert metadata["reason"] == reason
    assert "<" not in str(metadata), "no raw XML in audit metadata"


# ── SP-initiated flow and request correlation ─────────────────────────────────


async def test_sp_initiated_sign_in_succeeds_without_a_token_in_the_url(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    org, config = await _setup(db_session)
    user = await _seed_user(db_session, org)
    request_id, relay_state = await _initiate(client, org.id, "/chat?tab=1")
    before = _metric("success", "ok")

    response = await _post(
        client,
        org.id,
        signed_b64_for_config(config, user.email, in_response_to=request_id),
        relay_state,
    )

    assert response.status_code == 302, response.text
    location = urllib.parse.urlsplit(response.headers["location"])
    query = urllib.parse.parse_qs(location.query)
    assert location.path == "/sso/callback"
    assert query == {"next": ["/chat?tab=1"], "status": ["ok"]}
    assert "access_token" not in response.headers["location"]
    assert response.cookies.get("rudix_refresh_token")
    assert _metric("success", "ok") == before + 1
    session_row = (
        await db_session.execute(
            select(AuthRefreshSession).where(AuthRefreshSession.user_id == user.id)
        )
    ).scalar_one()
    assert session_row.auth_method == "sso"
    succeeded = await _audits(db_session, org.id, "auth.sso.login.succeeded")
    assert succeeded[-1].metadata_json["sp_initiated"] is True
    assert succeeded[-1].metadata_json["signed"] is True


async def test_initiate_stores_the_request_and_sanitises_next(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    org, _ = await _setup(db_session)
    request_id, relay_state = await _initiate(client, org.id, "https://evil.example/x")
    assert next_path_from_relay_state(relay_state) == "/dashboard"
    rows = (
        await db_session.execute(
            select(AuthOneTimeToken).where(AuthOneTimeToken.purpose == "saml_request")
        )
    ).scalars()
    assert [row.organization_id for row in rows] == [org.id]
    assert request_id.startswith("_")


async def test_unknown_in_response_to_is_rejected(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    org, config = await _setup(db_session)
    user = await _seed_user(db_session, org)
    response = await _post(
        client, org.id, signed_b64_for_config(config, user.email, in_response_to="_never-sent")
    )
    await _assert_rejected(response, db_session, org.id, "saml_in_response_to_unknown")


async def test_reused_in_response_to_is_rejected(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    org, config = await _setup(db_session)
    user = await _seed_user(db_session, org)
    request_id, _ = await _initiate(client, org.id)
    first = await _post(
        client, org.id, signed_b64_for_config(config, user.email, in_response_to=request_id)
    )
    assert first.status_code == 302
    second = await _post(
        client, org.id, signed_b64_for_config(config, user.email, in_response_to=request_id)
    )
    await _assert_rejected(second, db_session, org.id, "saml_in_response_to_unknown")


async def test_replayed_assertion_is_rejected(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    org, config = await _setup(db_session)
    user = await _seed_user(db_session, org)
    saml_b64 = signed_b64_for_config(config, user.email)
    assert (await _post(client, org.id, saml_b64)).status_code == 302
    before = _metric("rejected", "saml_replay")
    replay = await _post(client, org.id, saml_b64)
    await _assert_rejected(replay, db_session, org.id, "saml_replay")
    assert _metric("rejected", "saml_replay") == before + 1


async def test_idp_initiated_is_refused_when_disabled(
    client: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "sso_saml_allow_idp_initiated", False)
    org, config = await _setup(db_session)
    user = await _seed_user(db_session, org)
    response = await _post(client, org.id, signed_b64_for_config(config, user.email))
    await _assert_rejected(response, db_session, org.id, "saml_idp_initiated_disabled")
    request_id, _ = await _initiate(client, org.id)
    ok = await _post(
        client, org.id, signed_b64_for_config(config, user.email, in_response_to=request_id)
    )
    assert ok.status_code == 302


# ── Generic errors and certificate configuration ──────────────────────────────


@pytest.mark.parametrize(
    ("saml_b64", "reason"),
    [
        ("", "saml_missing"),
        ("not-valid-base64!!!", "saml_malformed"),
        (base64.b64encode(b"<x/>").decode(), "saml_not_a_response"),
        ("A" * 600_000, "saml_too_large"),
    ],
)
async def test_unreadable_responses_answer_one_generic_error(
    client: AsyncClient, db_session: AsyncSession, saml_b64: str, reason: str
) -> None:
    org, _ = await _setup(db_session)
    data = {"SAMLResponse": saml_b64} if saml_b64 else {}
    response = await client.post(f"{API}/auth/sso/{org.id}/callback", data=data)
    await _assert_rejected(response, db_session, org.id, reason)


async def test_unsigned_and_wrongly_signed_responses_are_rejected(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    org, config = await _setup(db_session)
    user = await _seed_user(db_session, org)
    unsigned = signed_b64_for_config(config, user.email, target="none")
    await _assert_rejected(
        await _post(client, org.id, unsigned), db_session, org.id, "saml_signature_missing"
    )
    forged = to_b64(
        signed_response(params_for_config(config, user.email), rsa_keys("Attacker IdP"))
    )
    await _assert_rejected(
        await _post(client, org.id, forged), db_session, org.id, "saml_signature_invalid"
    )


@pytest.mark.parametrize(
    ("certificate", "reason"),
    [(None, "sso_certificate_missing"), ("garbage", "saml_certificate_invalid")],
)
async def test_missing_or_unreadable_certificate_answers_503(
    client: AsyncClient, db_session: AsyncSession, certificate: str | None, reason: str
) -> None:
    org, config = await _setup(db_session, certificate=certificate)
    user = await _seed_user(db_session, org)
    response = await _post(client, org.id, signed_b64_for_config(config, user.email))
    assert response.status_code == 503
    assert response.json()["detail"]["code"] == "sso_certificate_missing"
    audits = await _audits(db_session, org.id, "auth.sso.callback.failed")
    assert audits[-1].metadata_json["reason"] == reason


async def test_unsigned_response_works_only_when_signatures_are_not_required(
    client: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "sso_saml_require_signature", False)
    org, config = await _setup(db_session, certificate=None)
    user = await _seed_user(db_session, org)
    response = await _post(client, org.id, signed_b64_for_config(config, user.email, target="none"))
    assert response.status_code == 302, response.text


async def test_disabled_configuration_answers_404(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    org, config = await _setup(db_session, enabled=False)
    response = await _post(client, org.id, signed_b64_for_config(config, "x@corp.example"))
    assert response.status_code == 404


# ── RelayState and redirect ───────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("/documents/1", "/documents/1"),
        ("/chat?x=1#y", "/chat?x=1#y"),
        ("https://evil.example/", "/dashboard"),
        ("//evil.example/", "/dashboard"),
        ("/\\evil.example", "/dashboard"),
        ("javascript:alert(1)", "/dashboard"),
        ("/\t/evil.example", "/dashboard"),
        ("relative/path", "/dashboard"),
        ("", "/dashboard"),
        (None, "/dashboard"),
        ("/" + "a" * 3000, "/dashboard"),
    ],
)
def test_safe_next_path(value: str | None, expected: str) -> None:
    assert safe_next_path(value) == expected


def _relay(next_path: str) -> str:
    query = urllib.parse.urlencode({"org": "x", "next": next_path})
    return base64.urlsafe_b64encode(query.encode()).decode()


def test_relay_state_decoding_falls_back_to_the_default() -> None:
    assert next_path_from_relay_state(None) == "/dashboard"
    assert next_path_from_relay_state("%%%not-base64") == "/dashboard"
    assert next_path_from_relay_state(base64.urlsafe_b64encode(b"\xff\xfe").decode()) == (
        "/dashboard"
    )
    assert next_path_from_relay_state(base64.urlsafe_b64encode(b"org=x").decode()) == ("/dashboard")
    # Legacy RelayState written before 0.9.0 ("org=...&next=/path", not URL-encoded).
    legacy = base64.urlsafe_b64encode(b"org=abc&next=/settings").decode()
    assert next_path_from_relay_state(legacy) == "/settings"


async def test_absolute_relay_state_is_ignored(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    org, config = await _setup(db_session)
    user = await _seed_user(db_session, org)
    response = await _post(
        client,
        org.id,
        signed_b64_for_config(config, user.email),
        _relay("https://evil.example/steal"),
    )
    assert response.status_code == 302
    query = urllib.parse.parse_qs(urllib.parse.urlsplit(response.headers["location"]).query)
    assert query["next"] == ["/dashboard"]


async def test_legacy_flag_puts_the_session_in_the_url(
    client: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "sso_callback_token_in_url", True)
    org, config = await _setup(db_session)
    user = await _seed_user(db_session, org)
    response = await _post(client, org.id, signed_b64_for_config(config, user.email))
    assert response.status_code == 302
    query = urllib.parse.parse_qs(urllib.parse.urlsplit(response.headers["location"]).query)
    assert query["access_token"][0]
    assert query["email"] == [user.email]
    assert query["organization_name"] == [org.name]
    assert query["status"] == ["ok"]


async def test_json_clients_get_the_session_body(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    org, config = await _setup(db_session)
    user = await _seed_user(db_session, org)
    response = await client.post(
        f"{API}/auth/sso/{org.id}/callback",
        data={"SAMLResponse": signed_b64_for_config(config, user.email)},
        headers={"accept": "application/json"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["access_token"]
    assert response.json()["user_id"] == str(user.id)


# ── Users and sessions ────────────────────────────────────────────────────────


async def test_sso_session_is_not_mfa_challenged_and_refreshes(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    org, config = await _setup(db_session)
    user = await _seed_user(db_session, org)
    await require_mfa(db_session, org.id)
    response = await _post(client, org.id, signed_b64_for_config(config, user.email))
    assert response.status_code == 302
    refresh = response.cookies.get("rudix_refresh_token")
    client.cookies.clear()
    refreshed = await client.post(f"{API}/auth/token/refresh", json={"refresh_token": refresh})
    assert refreshed.status_code == 200, refreshed.text


async def test_provisioned_and_existing_users_get_a_verified_email(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    org, config = await _setup(db_session)
    existing = await _seed_user(db_session, org)
    assert existing.email_verified_at is None
    assert (
        await _post(client, org.id, signed_b64_for_config(config, existing.email))
    ).status_code == 302
    await db_session.refresh(existing)
    assert existing.email_verified_at is not None

    email = f"new-{uuid4().hex[:6]}@corp.example"
    names = {"email": [email], "firstName": ["Grace"], "lastName": ["Hopper"]}
    provisioned = await _post(
        client, org.id, signed_b64_for_config(config, "opaque-id-123", attributes=names)
    )
    assert provisioned.status_code == 302, provisioned.text
    user = (await db_session.execute(select(User).where(User.email == email))).scalar_one()
    assert user.email_verified_at is not None
    assert user.display_name == "Grace Hopper"
    # 1.0.0 (B1): just-in-time users record SSO as their origin; existing users keep theirs.
    assert user.provisioned_by == "sso"
    await db_session.refresh(existing)
    assert existing.provisioned_by == "manual"


async def test_entra_claims_resolve_email_and_display_name(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    from tests.saml_support import entra_attributes

    org, config = await _setup(db_session)
    email = f"entra-{uuid4().hex[:6]}@corp.example"
    response = await _post(
        client,
        org.id,
        signed_b64_for_config(
            config, "object-id", attributes=entra_attributes(email), flavor="entra"
        ),
    )
    assert response.status_code == 302, response.text
    user = (await db_session.execute(select(User).where(User.email == email))).scalar_one()
    assert user.display_name == "Ada Lovelace"


async def test_response_without_an_email_is_rejected(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    org, config = await _setup(db_session)
    response = await _post(
        client, org.id, signed_b64_for_config(config, "opaque-id", attributes={})
    )
    await _assert_rejected(response, db_session, org.id, "saml_email_missing")


async def test_inactive_user_and_missing_membership_are_refused(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    org, config = await _setup(db_session)
    inactive = await _seed_user(db_session, org, active=False)
    response = await _post(client, org.id, signed_b64_for_config(config, inactive.email))
    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "sso_user_inactive"

    other_org = await _seed_org(db_session)
    outsider = await _seed_user(db_session, other_org)
    response = await _post(client, org.id, signed_b64_for_config(config, outsider.email))
    assert response.status_code == 403
    audits = await _audits(db_session, org.id, "auth.sso.callback.failed")
    assert audits[-1].metadata_json["reason"] == "membership_missing"
    # A refused sign-in does not mark the outsider's address verified.
    await db_session.refresh(outsider)
    assert outsider.email_verified_at is None


async def test_auto_provisioning_off_refuses_unknown_users(
    client: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "app_auth_auto_provision_users", False)
    org, config = await _setup(db_session)
    response = await _post(client, org.id, signed_b64_for_config(config, "nobody@corp.example"))
    assert response.status_code == 403
    audits = await _audits(db_session, org.id, "auth.sso.callback.failed")
    assert audits[-1].metadata_json["reason"] == "user_not_found"


async def test_response_for_one_organisation_fails_at_another(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    org_a, config_a = await _setup(db_session)
    org_b, _ = await _setup(db_session)
    user = await _seed_user(db_session, org_a)
    for_a = signed_b64_for_config(config_a, user.email)
    response = await _post(client, org_b.id, for_a)
    await _assert_rejected(response, db_session, org_b.id, "saml_destination_mismatch")
    without_destination = signed_b64_for_config(config_a, user.email, destination=None)
    response = await _post(client, org_b.id, without_destination)
    await _assert_rejected(response, db_session, org_b.id, "saml_audience_mismatch")


async def test_request_of_one_organisation_does_not_correlate_at_another(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    org_a, _ = await _setup(db_session)
    org_b, config_b = await _setup(db_session)
    user = await _seed_user(db_session, org_b)
    request_id, _ = await _initiate(client, org_a.id)
    response = await _post(
        client, org_b.id, signed_b64_for_config(config_b, user.email, in_response_to=request_id)
    )
    await _assert_rejected(response, db_session, org_b.id, "saml_in_response_to_unknown")


# ── Metadata import, admin status, settings ───────────────────────────────────


def test_metadata_import_keeps_every_signing_certificate() -> None:
    one, two = rsa_keys("Metadata one"), rsa_keys("Metadata two")
    metadata = f"""<md:EntityDescriptor xmlns:md="urn:oasis:names:tc:SAML:2.0:metadata"
        xmlns:ds="http://www.w3.org/2000/09/xmldsig#" entityID="https://idp.example.com">
      <md:IDPSSODescriptor>
        <md:KeyDescriptor use="signing"><ds:KeyInfo><ds:X509Data>
          <ds:X509Certificate>{one.cert_b64}</ds:X509Certificate>
        </ds:X509Data></ds:KeyInfo></md:KeyDescriptor>
        <md:KeyDescriptor><ds:KeyInfo><ds:X509Data>
          <ds:X509Certificate>{two.cert_b64}</ds:X509Certificate>
        </ds:X509Data></ds:KeyInfo></md:KeyDescriptor>
        <md:KeyDescriptor use="encryption"><ds:KeyInfo><ds:X509Data>
          <ds:X509Certificate>{rsa_keys("Encryption").cert_b64}</ds:X509Certificate>
        </ds:X509Data></ds:KeyInfo></md:KeyDescriptor>
        <md:SingleSignOnService Location="https://idp.example.com/sso"/>
      </md:IDPSSODescriptor>
    </md:EntityDescriptor>""".encode()
    parsed = _parse_saml_metadata(metadata)
    assert parsed["certificate"].count("BEGIN CERTIFICATE") == 2
    fallback = f"""<root xmlns:ds="http://www.w3.org/2000/09/xmldsig#">
      <ds:X509Certificate>{one.cert_b64}</ds:X509Certificate></root>""".encode()
    assert _parse_saml_metadata(fallback)["certificate"].count("BEGIN CERTIFICATE") == 1
    assert _parse_saml_metadata(b"<root/>")["certificate"] is None


def test_authn_request_is_deflated_and_escaped() -> None:
    url, request_id = _build_authn_request(
        'https://sp/"meta"', "https://idp/sso?tenant=1", "relay", acs_url="https://sp/acs"
    )
    assert url.startswith("https://idp/sso?tenant=1&SAMLRequest=")
    query = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
    xml = zlib.decompress(base64.b64decode(query["SAMLRequest"][0]), -15)
    request = etree.fromstring(xml)
    assert request.get("ID") == request_id
    assert request.get("AssertionConsumerServiceURL") == "https://sp/acs"


async def test_admin_config_reports_certificate_status(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    from tests.test_sso_api import _bearer, _seed_owner

    owner, org = await _seed_owner(db_session)
    auth = {"Authorization": f"Bearer {_bearer(owner, org)}"}
    two = rsa_keys("Status one").cert_pem + "\n" + rsa_keys("Status two").cert_pem
    response = await client.put(
        f"{API}/admin/sso", headers=auth, json={"domain": "status.example", "idp_certificate": two}
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["certificate_status"], body["certificate_count"]) == ("configured", 2)
    assert body["signature_required"] is True

    bad = await client.put(
        f"{API}/admin/sso", headers=auth, json={"domain": "status.example", "idp_certificate": "x"}
    )
    assert bad.status_code == 422
    assert bad.json()["detail"]["code"] == "sso_certificate_invalid"

    # A save without a certificate keeps the stored one (it is never sent to the client).
    kept = await client.put(f"{API}/admin/sso", headers=auth, json={"domain": "status.example"})
    assert (kept.json()["certificate_status"], kept.json()["certificate_count"]) == (
        "configured",
        2,
    )

    config = (
        await db_session.execute(select(OrgSSOConfig).where(OrgSSOConfig.organization_id == org.id))
    ).scalar_one()
    config.idp_certificate = "garbage"
    await db_session.commit()
    stored = await client.get(f"{API}/admin/sso", headers=auth)
    assert stored.json()["certificate_status"] == "invalid"
    config.idp_certificate = None
    await db_session.commit()
    missing = await client.get(f"{API}/admin/sso", headers=auth)
    assert (missing.json()["certificate_status"], missing.json()["certificate_count"]) == (
        "missing",
        0,
    )


def test_signature_requirement_can_be_off_only_in_development_and_test() -> None:
    base = valid_settings_kwargs()
    assert Settings(_env_file=None, **{**base, "sso_saml_require_signature": False})  # type: ignore[arg-type]
    with pytest.raises(ValidationError, match="SSO_SAML_REQUIRE_SIGNATURE"):
        Settings(
            _env_file=None,  # type: ignore[arg-type]
            **{
                **base,
                "sso_saml_require_signature": False,
                "environment": Environment.staging,
                "api_base_url": "https://api-staging.getrudix.com",
                "frontend_base_url": "https://staging.getrudix.com",
                "cors_origins": "https://staging.getrudix.com",
                "malware_scan_clamav_host": "clamav",
            },
        )
    with pytest.raises(ValidationError):
        Settings(_env_file=None, **{**base, "sso_saml_clock_skew_seconds": 601})  # type: ignore[arg-type]
