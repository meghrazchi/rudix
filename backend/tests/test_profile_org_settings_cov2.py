from __future__ import annotations

from uuid import uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import get_current_principal
from app.auth.models import AuthenticatedPrincipal
from app.main import app
from tests.test_profile_http_cov import _FakeStorage, _h, _user, client, storage

__all__ = ["client", "storage"]


@pytest.fixture
def principal_override():
    def _set(principal: AuthenticatedPrincipal) -> None:
        app.dependency_overrides[get_current_principal] = lambda: principal

    yield _set
    app.dependency_overrides.pop(get_current_principal, None)


@pytest.mark.asyncio
async def test_avatar_removal_survives_object_storage_failure(
    client: AsyncClient, db_session: AsyncSession, storage: _FakeStorage
) -> None:
    user, org = await _user(db_session, avatar_url="avatars/u/gone.png")
    storage.fail_delete = True
    response = await client.delete("/api/v1/me/avatar", headers=_h(user, org))
    assert response.status_code == 204
    await db_session.refresh(user)
    assert user.avatar_url is None
    assert storage.deletes == []


@pytest.mark.asyncio
async def test_account_deletion_survives_object_storage_failure(
    client: AsyncClient, db_session: AsyncSession, storage: _FakeStorage
) -> None:
    from app.models.user import User

    user, org = await _user(db_session, avatar_url="avatars/u/gone.png")
    user_id = user.id
    storage.fail_delete = True
    response = await client.delete("/api/v1/me", headers=_h(user, org))
    assert response.status_code == 204
    db_session.expire_all()
    assert await db_session.get(User, user_id) is None


@pytest.mark.asyncio
async def test_profile_is_404_when_the_user_row_no_longer_exists(
    client: AsyncClient, db_session: AsyncSession, principal_override
) -> None:
    principal_override(
        AuthenticatedPrincipal(user_id=str(uuid4()), organization_id=None, auth_provider="app")
    )
    response = await client.get("/api/v1/me")
    assert response.status_code == 404
    assert response.json()["detail"] == "User not found."


@pytest.mark.asyncio
async def test_organization_routes_are_404_without_a_matching_organization(
    client: AsyncClient, db_session: AsyncSession, principal_override
) -> None:
    for org_id in (None, str(uuid4())):
        principal_override(
            AuthenticatedPrincipal(
                user_id=str(uuid4()),
                organization_id=org_id,
                roles=["owner", "admin"],
                auth_provider="app",
            )
        )
        for method, path in (
            ("get", "/api/v1/organization"),
            ("patch", "/api/v1/organization"),
            ("get", "/api/v1/organization/settings"),
        ):
            kwargs = {"json": {"name": "New"}} if method == "patch" else {}
            response = await getattr(client, method)(path, **kwargs)
            assert response.status_code == 404, (org_id, method, path, response.text)
            assert "organization" in response.json()["detail"].lower()
