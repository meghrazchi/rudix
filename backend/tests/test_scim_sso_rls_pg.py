"""SCIM and SAML on PostgreSQL: tenant binding under strict RLS and single-use state (R09-10).

- SCIM requests run as the non-owner probe role under ``strict`` with no tenant bound when
  the request starts; the token's organisation is bound after authentication, so the audit
  rows are written (and without the binding they are refused).
- An SSO callback under the same conditions signs in and refuses a replay.
- Two concurrent registrations of one assertion ID, or two concurrent consumptions of one
  AuthnRequest ID, succeed exactly once.
"""

from __future__ import annotations

import asyncio
import secrets
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr
from sqlalchemy import delete, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.auth.factory import get_auth_provider
from app.core.config import AuthProvider, RlsEnforcement, settings
from app.core.metrics import registry
from app.db.session import get_db_session
from app.db.tenant_context import bind_session_tenant
from app.domains.scim.services.scim_service import _hash_token
from app.domains.sso.services import saml_state
from app.domains.sso.services.saml_signature import SamlValidationError
from app.domains.sso.services.saml_validation import ValidatedAssertion
from app.interfaces.http import scim_common
from app.main import app
from app.models.auth_one_time_token import AuthOneTimeToken
from app.models.enums import OrganizationRole
from app.models.org_scim_config import OrgSCIMConfig
from app.models.organization import Organization
from app.models.organization_member import OrganizationMember
from app.models.user import User
from tests.conftest import RLS_PROBE_ROLE, RlsProbe
from tests.saml_support import seed_sso_config, signed_b64_for_config

pytestmark = [pytest.mark.asyncio, pytest.mark.requires_postgres]
SCIM = "/api/v1/scim/v2"
USER_SCHEMA = "urn:ietf:params:scim:schemas:core:2.0:User"


@pytest_asyncio.fixture
async def probe_client(
    monkeypatch: pytest.MonkeyPatch, rls_probe_session: RlsProbe
) -> AsyncIterator[AsyncClient]:
    for name, value in {
        "auth_provider": AuthProvider.app,
        "app_auth_secret": SecretStr("test-secret"),
        "app_auth_issuer": "rudix-test",
        "app_auth_audience": "rudix-test-audience",
        "app_auth_auto_provision_users": True,
        "rate_limit_enabled": False,
        "metrics_enabled": True,
        "rls_enforcement": RlsEnforcement.strict,
    }.items():
        monkeypatch.setattr(settings, name, value)
    get_auth_provider.cache_clear()
    session = rls_probe_session.session

    async def _override_db() -> AsyncIterator[AsyncSession]:
        yield session

    app.dependency_overrides[get_db_session] = _override_db
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as c:
        yield c
    app.dependency_overrides.clear()
    get_auth_provider.cache_clear()


async def _become_unbound_probe(probe: RlsProbe) -> None:
    session = probe.session
    await session.execute(
        text(f"GRANT UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO {RLS_PROBE_ROLE}")
    )
    await session.execute(
        text(f"GRANT USAGE ON ALL SEQUENCES IN SCHEMA public TO {RLS_PROBE_ROLE}")
    )
    await probe.become_probe(organization_id=None, mode="strict")
    await session.commit()


async def _reset_to_unbound(probe: RlsProbe) -> None:
    bind_session_tenant(probe.session, None)
    await probe.become_probe(organization_id=None, mode="strict")


async def _owner_rows(probe: RlsProbe, sql: str, params: dict[str, Any]) -> list[Any]:
    await probe.become_owner()
    return list((await probe.session.execute(text(sql), params)).all())


def _bindings(path: str) -> float:
    value = registry.get_sample_value("rudix_rls_resolved_tenant_bindings_total", {"path": path})
    return float(value or 0.0)


async def _seed_scim_org(session: AsyncSession) -> tuple[Organization, dict[str, str]]:
    org = Organization(name=f"SCIM RLS {uuid4().hex[:8]}", slug=f"scim-rls-{uuid4().hex[:8]}")
    session.add(org)
    await session.flush()
    raw = secrets.token_hex(32)
    session.add(
        OrgSCIMConfig(
            organization_id=org.id, enabled=True, token_hash=_hash_token(raw), token_hint=raw[-4:]
        )
    )
    await session.commit()
    return org, {"Authorization": f"Bearer {raw}"}


async def test_scim_writes_bind_the_token_organisation_under_strict(
    probe_client: AsyncClient, rls_probe_session: RlsProbe
) -> None:
    org, auth = await _seed_scim_org(rls_probe_session.session)
    other, other_auth = await _seed_scim_org(rls_probe_session.session)
    await _become_unbound_probe(rls_probe_session)
    before = _bindings("scim")

    created = await probe_client.post(
        f"{SCIM}/Users",
        headers=auth,
        json={"schemas": [USER_SCHEMA], "userName": f"rls-{uuid4().hex[:6]}@corp.example"},
    )
    assert created.status_code == 201, created.text
    user_id = created.json()["id"]
    patched = await probe_client.patch(
        f"{SCIM}/Users/{user_id}",
        headers=auth,
        json={"Operations": [{"op": "Replace", "path": "active", "value": "False"}]},
    )
    assert patched.status_code == 200, patched.text
    # The test shares one session across requests; a real request starts unbound.
    await _reset_to_unbound(rls_probe_session)
    cross = await probe_client.get(f"{SCIM}/Users/{user_id}", headers=other_auth)
    assert cross.status_code == 404
    await _reset_to_unbound(rls_probe_session)
    deleted = await probe_client.delete(f"{SCIM}/Users/{user_id}", headers=auth)
    assert deleted.status_code == 204

    assert _bindings("scim") == before + 4
    rows = await _owner_rows(
        rls_probe_session,
        "SELECT action, organization_id FROM audit_logs WHERE resource_id = :user "
        "ORDER BY created_at",
        {"user": UUID(user_id)},
    )
    assert [row[0] for row in rows] == [
        "scim.user.provisioned",
        "scim.user.patched",
        "scim.user.deprovisioned",
    ]
    assert {row[1] for row in rows} == {org.id}
    assert other.id != org.id


async def test_scim_audit_write_is_refused_without_the_binding(
    probe_client: AsyncClient, rls_probe_session: RlsProbe, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Control: without the tenant binding, strict RLS refuses the audit insert."""
    _, auth = await _seed_scim_org(rls_probe_session.session)
    await _become_unbound_probe(rls_probe_session)

    async def _no_binding(*_args: object, **_kwargs: object) -> None:
        return None

    monkeypatch.setattr(scim_common, "bind_resolved_tenant", _no_binding)
    with pytest.raises(Exception, match="row-level security"):
        await probe_client.post(
            f"{SCIM}/Users",
            headers=auth,
            json={"schemas": [USER_SCHEMA], "userName": f"no-{uuid4().hex[:6]}@corp.example"},
        )


async def test_sso_callback_signs_in_and_refuses_replay_under_strict(
    probe_client: AsyncClient, rls_probe_session: RlsProbe
) -> None:
    session = rls_probe_session.session
    org = Organization(name=f"SSO RLS {uuid4().hex[:8]}", slug=f"sso-rls-{uuid4().hex[:8]}")
    session.add(org)
    await session.flush()
    user = User(
        organization_id=org.id,
        external_auth_id=f"sso-rls-{uuid4().hex[:8]}",
        email=f"sso-rls-{uuid4().hex[:8]}@corp.example",
    )
    session.add(user)
    await session.flush()
    session.add(
        OrganizationMember(
            organization_id=org.id, user_id=user.id, role=OrganizationRole.member.value
        )
    )
    config = await seed_sso_config(session, org.id)
    saml_b64 = signed_b64_for_config(config, user.email)
    await _become_unbound_probe(rls_probe_session)

    first = await probe_client.post(
        f"/api/v1/auth/sso/{org.id}/callback", data={"SAMLResponse": saml_b64}
    )
    assert first.status_code == 302, first.text
    replay = await probe_client.post(
        f"/api/v1/auth/sso/{org.id}/callback", data={"SAMLResponse": saml_b64}
    )
    assert replay.status_code == 400
    rows = await _owner_rows(
        rls_probe_session,
        "SELECT action, metadata->>'reason' FROM audit_logs WHERE organization_id = :org "
        "AND action LIKE 'auth.sso.%' ORDER BY created_at",
        {"org": org.id},
    )
    assert [(row[0], row[1]) for row in rows] == [
        ("auth.sso.login.succeeded", None),
        ("auth.sso.callback.failed", "saml_replay"),
    ]


# ── Concurrency of the single-use state ───────────────────────────────────────


async def _race(
    factory: async_sessionmaker[AsyncSession],
    attempt: Callable[[AsyncSession], Awaitable[bool]],
) -> list[bool]:
    start = asyncio.Event()

    async def _one() -> bool:
        async with factory() as session:
            await session.connection()
            await start.wait()
            ok = await attempt(session)
            await session.commit()
            return ok

    racers = [asyncio.create_task(_one()) for _ in range(2)]
    await asyncio.sleep(0.05)
    start.set()
    return sorted(await asyncio.gather(*racers))


def _assertion(org_id: UUID, *, in_response_to: str | None) -> ValidatedAssertion:
    return ValidatedAssertion(
        name_id="race@corp.example",
        assertion_id=f"_race-{uuid4().hex}",
        issuer="https://idp.example.com",
        in_response_to=in_response_to,
        not_on_or_after=datetime.now(UTC) + timedelta(minutes=5),
        signed=True,
    )


async def test_assertion_and_request_ids_are_used_once_under_concurrency(
    pg_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with pg_session_factory() as session:
        org = Organization(name=f"SAML race {uuid4().hex[:8]}", slug=f"saml-race-{uuid4().hex[:8]}")
        session.add(org)
        await session.flush()
        request_id = f"_req-{uuid4().hex}"
        await saml_state.remember_request(session, organization_id=org.id, request_id=request_id)
        await session.commit()
        org_id = org.id
    try:
        assertion = _assertion(org_id, in_response_to=None)

        async def _register(session: AsyncSession) -> bool:
            try:
                await saml_state.register_assertion(
                    session, organization_id=org_id, assertion=assertion, now=datetime.now(UTC)
                )
            except SamlValidationError:
                return False
            return True

        assert await _race(pg_session_factory, _register) == [False, True]

        answer = _assertion(org_id, in_response_to=request_id)

        async def _consume(session: AsyncSession) -> bool:
            try:
                await saml_state.check_correlation(
                    session, organization_id=org_id, assertion=answer
                )
            except SamlValidationError:
                return False
            return True

        assert await _race(pg_session_factory, _consume) == [False, True]
    finally:
        async with pg_session_factory() as session:
            await session.execute(
                delete(AuthOneTimeToken).where(AuthOneTimeToken.organization_id == org_id)
            )
            await session.execute(delete(Organization).where(Organization.id == org_id))
            await session.commit()
