"""Not-found, conflict and isolation paths of custom role management."""

import os
from uuid import uuid4

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncSession

os.environ.setdefault("ENVIRONMENT", "test")
os.environ.setdefault("API_BASE_URL", "http://localhost:8000")
os.environ.setdefault("FRONTEND_BASE_URL", "http://localhost:3000")
os.environ.setdefault(
    "DATABASE_URL", "postgresql+asyncpg://postgres:postgres@localhost:5432/rag_app"
)
os.environ.setdefault("QDRANT_URL", "http://localhost:6333")
os.environ.setdefault("QDRANT_COLLECTION", "documents")
os.environ.setdefault("OBJECT_STORAGE_ENDPOINT", "http://localhost:9000")
os.environ.setdefault("OBJECT_STORAGE_ACCESS_KEY", "storageadmin")
os.environ.setdefault("OBJECT_STORAGE_SECRET_KEY", "storageadmin")
os.environ.setdefault("OBJECT_STORAGE_BUCKET", "documents")
os.environ.setdefault("RABBITMQ_URL", "amqp://admin:admin123@localhost:5672//")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")
os.environ.setdefault("OPENAI_API_KEY", "sk-test")
os.environ.setdefault("AUTH_PROVIDER", "app")
os.environ.setdefault("APP_AUTH_SECRET", "test-secret")

from app.auth.factory import get_auth_provider
from app.auth.token_codec import create_app_access_token
from app.core.config import AuthProvider, settings
from app.db.session import get_db_session
from app.main import app
from app.models.enums import OrganizationRole
from app.models.organization import Organization
from app.models.organization_member import OrganizationMember
from app.models.permissions import PermissionType
from app.models.user import User

ROLES = "/api/v1/admin/roles"


@pytest_asyncio.fixture
async def client(monkeypatch: pytest.MonkeyPatch, db_session: AsyncSession) -> AsyncClient:
    monkeypatch.setattr(settings, "auth_provider", AuthProvider.app)
    monkeypatch.setattr(settings, "app_auth_secret", SecretStr("test-secret"))
    monkeypatch.setattr(settings, "app_auth_issuer", "rudix-test")
    monkeypatch.setattr(settings, "app_auth_audience", "rudix-test-audience")
    monkeypatch.setattr(settings, "rate_limit_enabled", False)
    get_auth_provider.cache_clear()

    async def _override() -> AsyncSession:
        yield db_session

    app.dependency_overrides[get_db_session] = _override
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as c:
        yield c
    app.dependency_overrides.clear()


async def _admin(db: AsyncSession) -> tuple[User, Organization]:
    org = Organization(name="Roles Cov", slug=f"rc-{uuid4().hex[:8]}")
    db.add(org)
    await db.flush()
    user = User(
        organization_id=org.id,
        external_auth_id=f"rc-{uuid4().hex[:8]}",
        email=f"rc-{uuid4().hex[:8]}@example.com",
    )
    db.add(user)
    await db.flush()
    db.add(
        OrganizationMember(
            organization_id=org.id, user_id=user.id, role=OrganizationRole.admin.value
        )
    )
    await db.commit()
    return user, org


def _h(user: User, org: Organization) -> dict[str, str]:
    token = create_app_access_token(
        subject=user.external_auth_id, organization_id=str(org.id), expires_in_seconds=600
    )
    return {"Authorization": f"Bearer {token}", "X-Organization-ID": str(org.id)}


async def _create(client: AsyncClient, user: User, org: Organization, name: str) -> dict:
    response = await client.post(
        ROLES,
        json={"name": name, "permissions": [PermissionType.documents_view.value]},
        headers=_h(user, org),
    )
    assert response.status_code == 201, response.text
    return response.json()


@pytest.mark.asyncio
async def test_role_lookup_update_delete_report_404_for_bad_unknown_or_foreign_ids(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    admin, org = await _admin(db_session)
    other_admin, other_org = await _admin(db_session)
    foreign = await _create(client, other_admin, other_org, "Foreign")

    for role_id in ("not-a-uuid", str(uuid4()), foreign["id"]):
        url = f"{ROLES}/{role_id}"
        got = await client.get(url, headers=_h(admin, org))
        patched = await client.patch(url, json={"description": "x"}, headers=_h(admin, org))
        deleted = await client.delete(url, headers=_h(admin, org))
        for response in (got, patched, deleted):
            assert response.status_code == 404
            assert response.json()["detail"] == "Role not found"

    survivor = await client.get(f"{ROLES}/{foreign['id']}", headers=_h(other_admin, other_org))
    assert survivor.status_code == 200
    assert survivor.json()["description"] is None


@pytest.mark.asyncio
async def test_role_names_must_be_unique_within_an_organization(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    admin, org = await _admin(db_session)
    other_admin, other_org = await _admin(db_session)
    first = await _create(client, admin, org, "Analyst")
    second = await _create(client, admin, org, "Reviewer-ish")

    duplicate = await client.post(
        ROLES, json={"name": "Analyst", "permissions": []}, headers=_h(admin, org)
    )
    assert duplicate.status_code == 409
    assert duplicate.json()["detail"] == "A custom role with this name already exists"

    rename_conflict = await client.patch(
        f"{ROLES}/{second['id']}", json={"name": "Analyst"}, headers=_h(admin, org)
    )
    assert rename_conflict.status_code == 409

    same_name_ok = await client.patch(
        f"{ROLES}/{first['id']}",
        json={"name": "Analyst", "description": "kept"},
        headers=_h(admin, org),
    )
    assert same_name_ok.status_code == 200
    assert same_name_ok.json()["description"] == "kept"

    other_org_same_name = await client.post(
        ROLES, json={"name": "Analyst", "permissions": []}, headers=_h(other_admin, other_org)
    )
    assert other_org_same_name.status_code == 201


@pytest.mark.asyncio
async def test_builtin_role_names_are_rejected(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    admin, org = await _admin(db_session)
    response = await client.post(
        ROLES, json={"name": "Admin", "permissions": []}, headers=_h(admin, org)
    )
    assert response.status_code == 422
    assert "built-in role" in response.text


@pytest.mark.asyncio
async def test_deleted_role_is_gone(client: AsyncClient, db_session: AsyncSession) -> None:
    admin, org = await _admin(db_session)
    role = await _create(client, admin, org, "Temp")

    deleted = await client.delete(f"{ROLES}/{role['id']}", headers=_h(admin, org))
    assert deleted.status_code == 204
    assert (await client.get(f"{ROLES}/{role['id']}", headers=_h(admin, org))).status_code == 404
    assert (await client.delete(f"{ROLES}/{role['id']}", headers=_h(admin, org))).status_code == 404
