"""The last two unbound unauthenticated paths bind their tenant under strict RLS (1.0.0, C1).

``docs/22`` ("Known gaps before strict") listed invitation acceptance and the browser OAuth
callback as writing strict tables with no tenant bound. Each runs here as the non-owner
probe role under ``strict`` with no tenant bound when it starts; a control run with the
binding replaced by a no-op shows that the binding is what makes the strict write work.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, datetime
from uuid import uuid4

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.factory import get_auth_provider
from app.core.config import AuthProvider, RlsEnforcement, settings
from app.db.session import get_db_session
from app.domains.connectors.services import oauth_lifecycle
from app.domains.team.services.invitation_service import (
    generate_invite_token,
    hash_invite_token,
    invite_expires_at,
)
from app.interfaces.http import team_invitations
from app.main import app
from app.models.organization import Organization
from app.models.organization_invitation import OrganizationInvitation
from app.models.user import User
from tests.conftest import RlsProbe
from tests.test_connector_credentials_f239 import (
    _FakeOAuthTokenClient,
    _seed_connector_context,
    _service,
)
from tests.test_rls_resolved_tenant_pg import (
    _assert_ran_as_probe,
    _become_unbound_probe,
    _bindings,
    _owner_rows,
)

pytestmark = [pytest.mark.requires_postgres, pytest.mark.isolation]


@pytest_asyncio.fixture
async def probe_client(
    monkeypatch: pytest.MonkeyPatch, rls_probe_session: RlsProbe
) -> AsyncIterator[AsyncClient]:
    for name, value in {
        "auth_provider": AuthProvider.app,
        "app_auth_secret": SecretStr("test-secret"),
        "app_auth_issuer": "rudix-test",
        "app_auth_audience": "rudix-test-audience",
        "rate_limit_enabled": False,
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


async def _seed_invitation(session: AsyncSession) -> tuple[Organization, str]:
    org = Organization(name=f"Org {uuid4().hex[:6]}", slug=f"org-{uuid4().hex[:8]}")
    session.add(org)
    await session.flush()
    email = f"invitee-{uuid4().hex[:8]}@example.com"
    session.add(
        User(
            organization_id=org.id,
            external_auth_id=f"invite::{uuid4()}",
            email=email,
            display_name="Invitee",
        )
    )
    raw_token = generate_invite_token()
    session.add(
        OrganizationInvitation(
            organization_id=org.id,
            email=email,
            role="member",
            token_hash=hash_invite_token(raw_token),
            status="pending",
            expires_at=invite_expires_at(),
            resend_count=0,
        )
    )
    await session.commit()
    return org, raw_token


async def test_invitation_accept_binds_the_invitation_organisation(
    probe_client: AsyncClient, rls_probe_session: RlsProbe
) -> None:
    org, raw_token = await _seed_invitation(rls_probe_session.session)
    await _become_unbound_probe(rls_probe_session)
    before = _bindings("invitation_accept")

    response = await probe_client.post("/api/v1/team/invitations/accept", json={"token": raw_token})

    assert response.status_code == 200, response.text
    assert _bindings("invitation_accept") == before + 1
    await _assert_ran_as_probe(rls_probe_session)
    rows = await _owner_rows(
        rls_probe_session,
        "SELECT organization_id FROM audit_logs WHERE action = 'team.invitation.accepted' "
        "AND organization_id = :org",
        {"org": org.id},
    )
    assert [row[0] for row in rows] == [org.id]


async def test_invitation_accept_without_binding_cannot_write_under_strict(
    probe_client: AsyncClient, rls_probe_session: RlsProbe, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Control: with the binding removed, strict RLS refuses the audit insert."""
    _, raw_token = await _seed_invitation(rls_probe_session.session)
    await _become_unbound_probe(rls_probe_session)

    async def _no_binding(*_args: object, **_kwargs: object) -> None:
        return None

    monkeypatch.setattr(team_invitations, "bind_resolved_tenant", _no_binding)
    with pytest.raises(Exception, match="row-level security"):
        await probe_client.post("/api/v1/team/invitations/accept", json={"token": raw_token})


async def _begin_connect(probe: RlsProbe) -> tuple[object, str, object]:
    session = probe.session
    context = await _seed_connector_context(session)
    service = _service(_FakeOAuthTokenClient())
    connect = await service.begin_connect(
        session,
        organization_id=context.organization_id,
        provider_key="confluence",
        redirect_uri="https://app.example.test/oauth/callback",
        user_id=context.user_id,
        display_name="Confluence",
    )
    await session.commit()
    return service, connect.state, context.organization_id


async def test_oauth_browser_callback_binds_the_state_organisation(
    rls_probe_session: RlsProbe, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "rls_enforcement", RlsEnforcement.strict)
    service, state, organization_id = await _begin_connect(rls_probe_session)
    await _become_unbound_probe(rls_probe_session)
    before = _bindings("connector_oauth_callback")

    connection = await service.complete_callback_public(  # type: ignore[attr-defined]
        rls_probe_session.session, state=state, code="oauth-code", now=datetime.now(tz=UTC)
    )

    assert connection.organization_id == organization_id
    assert _bindings("connector_oauth_callback") == before + 1
    await _assert_ran_as_probe(rls_probe_session)
    rows = await _owner_rows(
        rls_probe_session,
        "SELECT organization_id FROM connector_credentials WHERE connection_id = :id",
        {"id": connection.id},
    )
    assert [row[0] for row in rows] == [organization_id]


async def test_oauth_browser_callback_without_binding_cannot_write_under_strict(
    rls_probe_session: RlsProbe, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "rls_enforcement", RlsEnforcement.strict)
    service, state, _ = await _begin_connect(rls_probe_session)
    await _become_unbound_probe(rls_probe_session)

    async def _no_binding(*_args: object, **_kwargs: object) -> None:
        return None

    monkeypatch.setattr(oauth_lifecycle, "bind_resolved_tenant", _no_binding)
    session = rls_probe_session.session
    with pytest.raises(Exception):  # noqa: B017 - the driver error class varies
        await service.complete_callback_public(  # type: ignore[attr-defined]
            session, state=state, code="oauth-code", now=datetime.now(tz=UTC)
        )
        await session.flush()
