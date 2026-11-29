# ruff: noqa: I001
from tests.cov_http3_support import seed_org  # sets env defaults first

from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
from fastapi import HTTPException
from httpx import AsyncClient
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.datastructures import Headers

from app.auth.dependencies import get_current_principal
from app.auth.models import AuthenticatedPrincipal
from app.interfaces.http import auth as auth_module
from app.main import app
from app.models.auth_session import AuthRefreshSession
from app.models.user import User
from tests.test_auth_http_cov import _login, _seed_password_user, naive_clock

pytest_plugins = ["tests.cov_http3_support"]

__all__ = ["naive_clock"]


@pytest.fixture
def principal_override():
    def _set(principal: AuthenticatedPrincipal) -> None:
        app.dependency_overrides[get_current_principal] = lambda: principal

    yield _set
    app.dependency_overrides.pop(get_current_principal, None)


@pytest.mark.asyncio
async def test_subject_lookup_falls_back_to_the_external_auth_id(db_session: AsyncSession) -> None:
    user, _ = await _seed_password_user(db_session)
    by_external = await auth_module._resolve_user_from_subject(
        db_session, subject=user.external_auth_id
    )
    assert by_external is not None and by_external.id == user.id
    by_uuid = await auth_module._resolve_user_from_subject(db_session, subject=str(user.id))
    assert by_uuid is not None and by_uuid.id == user.id
    assert await auth_module._resolve_user_from_subject(db_session, subject="nobody") is None


def test_membership_selection_rules() -> None:
    org_a, org_b = uuid4(), uuid4()

    def user(memberships: list[Any], home: Any) -> Any:
        return SimpleNamespace(memberships=memberships, organization_id=home)

    member_a = SimpleNamespace(organization_id=org_a)
    member_b = SimpleNamespace(organization_id=org_b)
    select_membership = auth_module._select_active_membership
    with pytest.raises(HTTPException) as empty:
        select_membership(user([], org_a), organization_id=None)  # type: ignore[arg-type]
    assert (empty.value.status_code, empty.value.detail) == (
        403,
        "No organization membership found for principal",
    )
    both = user([member_a, member_b], org_b)
    assert select_membership(both, organization_id=str(org_a)) is member_a  # type: ignore[arg-type]
    assert select_membership(both, organization_id=None) is member_b  # type: ignore[arg-type]
    with pytest.raises(HTTPException) as foreign:
        select_membership(both, organization_id=str(uuid4()))  # type: ignore[arg-type]
    assert foreign.value.detail == "Cross-organization access is not allowed"
    # the home organisation has no membership row: the first membership is used
    stray = user([member_a], org_b)
    assert select_membership(stray, organization_id=None) is member_a  # type: ignore[arg-type]


def test_bearer_token_extraction_from_the_authorization_header() -> None:
    def request(**headers: str) -> Any:
        return SimpleNamespace(headers=Headers(headers))

    extract = auth_module._extract_bearer_token_from_request
    assert extract(request()) is None
    assert extract(request(authorization="Basic abc")) is None
    assert extract(request(authorization="Bearer   ")) is None
    assert extract(request(authorization="bearer  tok ")) == "tok"


@pytest.mark.asyncio
async def test_auto_provisioning_fails_closed_when_the_user_cannot_be_reloaded(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def missing(*_a: Any, **_k: Any) -> None:
        return None

    monkeypatch.setattr(auth_module._repository, "get_user_by_id", missing)
    with pytest.raises(HTTPException) as exc:
        await auth_module._auto_provision_user(db_session, email="fresh.person@example.com")
    assert (exc.value.status_code, exc.value.detail) == (500, "User provisioning failed")


@pytest.mark.asyncio
async def test_refresh_for_a_deleted_user_revokes_the_session(
    cov_client: AsyncClient, db_session: AsyncSession, naive_clock: None
) -> None:
    user, _ = await _seed_password_user(db_session)
    body = await _login(cov_client, user.email)
    await db_session.execute(delete(User).where(User.id == user.id))
    await db_session.commit()

    response = await cov_client.post(
        "/api/v1/auth/token/refresh", json={"refresh_token": body["refresh_token"]}
    )
    assert response.status_code == 401
    assert response.json()["detail"] == "Unknown principal"
    session = (await db_session.execute(select(AuthRefreshSession))).scalar_one()
    assert session.revoked_at is not None
    assert session.revoked_reason == "user_missing"


@pytest.mark.asyncio
async def test_refresh_denies_a_token_whose_organization_no_longer_matches_the_session(
    cov_client: AsyncClient, db_session: AsyncSession, naive_clock: None
) -> None:
    user, _ = await _seed_password_user(db_session)
    body = await _login(cov_client, user.email)
    other = await seed_org(db_session)
    session = (await db_session.execute(select(AuthRefreshSession))).scalar_one()
    session.organization_id = other.id
    await db_session.commit()

    response = await cov_client.post(
        "/api/v1/auth/token/refresh", json={"refresh_token": body["refresh_token"]}
    )
    assert response.status_code == 403
    assert response.json()["detail"] == "Cross-organization access is not allowed"


@pytest.mark.asyncio
async def test_refresh_token_without_an_organization_claim_uses_the_session_organization(
    cov_client: AsyncClient,
    db_session: AsyncSession,
    naive_clock: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user, org = await _seed_password_user(db_session)
    body = await _login(cov_client, user.email)
    real_decode = auth_module.decode_app_refresh_token

    def without_org(token: str) -> dict[str, object]:
        claims = dict(real_decode(token))
        claims.pop("org_id", None)
        return claims

    monkeypatch.setattr(auth_module, "decode_app_refresh_token", without_org)
    response = await cov_client.post(
        "/api/v1/auth/token/refresh", json={"refresh_token": body["refresh_token"]}
    )
    assert response.status_code == 200, response.text
    assert response.json()["organization_id"] == str(org.id)


@pytest.mark.asyncio
async def test_current_session_rejects_unusable_access_tokens(
    cov_client: AsyncClient,
    db_session: AsyncSession,
    principal_override: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user, org = await _seed_password_user(db_session)
    principal_override(
        AuthenticatedPrincipal(
            user_id=str(user.id),
            organization_id=str(org.id),
            roles=["member"],
            auth_provider="app",
        )
    )
    url = "/api/v1/auth/session"
    missing = await cov_client.get(url)
    assert (missing.status_code, missing.json()["detail"]) == (401, "Missing bearer token")

    headers = {"Authorization": "Bearer anything"}
    for claims, detail in (
        ({}, "Token session is missing"),
        ({"session_id": "not-a-uuid"}, "Token session is missing"),
        ({"session_id": str(uuid4()), "exp": "soon"}, "Token expiration is invalid"),
    ):
        monkeypatch.setattr(auth_module, "decode_app_access_token", lambda _t, c=claims: c)
        response = await cov_client.get(url, headers=headers)
        assert (response.status_code, response.json()["detail"]) == (401, detail)

    monkeypatch.setattr(
        auth_module,
        "decode_app_access_token",
        lambda _t: {"session_id": str(uuid4()), "exp": 4_000_000_000},
    )
    principal_override(
        AuthenticatedPrincipal(
            user_id=str(uuid4()), organization_id=str(org.id), roles=["member"], auth_provider="app"
        )
    )
    unknown = await cov_client.get(url, headers=headers)
    assert (unknown.status_code, unknown.json()["detail"]) == (401, "Unknown principal")


@pytest.mark.asyncio
async def test_effective_permissions_ignore_malformed_identifiers(
    cov_client: AsyncClient, db_session: AsyncSession, principal_override: Any
) -> None:
    principal_override(
        AuthenticatedPrincipal(
            user_id="not-a-uuid",
            organization_id=str(uuid4()),
            roles=["viewer"],
            auth_provider="app",
        )
    )
    response = await cov_client.get("/api/v1/auth/effective-permissions")
    assert response.status_code == 200
    body = response.json()
    assert body["role"] == "viewer"
    assert body["custom_role_id"] is None
    assert body["permissions"] == sorted(body["permissions"])
