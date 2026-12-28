"""Job listing, lookup and download edge paths of workspace portability."""

import os
from uuid import UUID, uuid4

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
from app.models.user import User

BASE = "/api/v1/admin/portability"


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


async def _principal(
    db: AsyncSession, role: OrganizationRole = OrganizationRole.admin
) -> tuple[User, Organization]:
    org = Organization(name="Port Cov", slug=f"pc-{uuid4().hex[:8]}")
    db.add(org)
    await db.flush()
    user = User(
        organization_id=org.id,
        external_auth_id=f"pc-{uuid4().hex[:8]}",
        email=f"pc-{uuid4().hex[:8]}@example.com",
    )
    db.add(user)
    await db.flush()
    db.add(OrganizationMember(organization_id=org.id, user_id=user.id, role=role.value))
    await db.commit()
    return user, org


def _h(user: User, org: Organization) -> dict[str, str]:
    token = create_app_access_token(
        subject=user.external_auth_id, organization_id=str(org.id), expires_in_seconds=600
    )
    return {"Authorization": f"Bearer {token}", "X-Organization-ID": str(org.id)}


async def _export(client: AsyncClient, user: User, org: Organization) -> dict:
    response = await client.post(
        f"{BASE}/exports", json={"sections": ["collections"]}, headers=_h(user, org)
    )
    assert response.status_code == 201, response.text
    return response.json()


@pytest.mark.asyncio
async def test_jobs_are_listed_paginated_and_scoped_to_the_organization(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    admin, org = await _principal(db_session)
    other_admin, other_org = await _principal(db_session)
    first = await _export(client, admin, org)
    second = await _export(client, admin, org)
    foreign = await _export(client, other_admin, other_org)

    listed = await client.get(f"{BASE}/jobs", headers=_h(admin, org))
    assert listed.status_code == 200
    body = listed.json()
    assert body["total"] == 2
    assert {item["job_id"] for item in body["items"]} == {first["job_id"], second["job_id"]}
    assert foreign["job_id"] not in {item["job_id"] for item in body["items"]}

    page = await client.get(f"{BASE}/jobs?limit=1&offset=1", headers=_h(admin, org))
    assert len(page.json()["items"]) == 1
    assert (page.json()["limit"], page.json()["offset"], page.json()["total"]) == (1, 1, 2)
    assert (await client.get(f"{BASE}/jobs?limit=0", headers=_h(admin, org))).status_code == 422


@pytest.mark.asyncio
async def test_job_lookup_and_download_hide_other_organizations_jobs(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    admin, org = await _principal(db_session)
    other_admin, other_org = await _principal(db_session)
    mine = await _export(client, admin, org)
    foreign = await _export(client, other_admin, other_org)

    got = await client.get(f"{BASE}/jobs/{mine['job_id']}", headers=_h(admin, org))
    assert got.status_code == 200
    assert got.json()["job_id"] == mine["job_id"]

    for suffix in ("", "/download"):
        for job_id in (foreign["job_id"], str(uuid4())):
            response = await client.get(f"{BASE}/jobs/{job_id}{suffix}", headers=_h(admin, org))
            assert response.status_code == 404
            assert response.json()["detail"] == "Portability job not found"


@pytest.mark.asyncio
async def test_download_returns_attachment_and_conflicts_without_artifact(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    admin, org = await _principal(db_session)
    job = await _export(client, admin, org)

    download = await client.get(f"{BASE}/jobs/{job['job_id']}/download", headers=_h(admin, org))
    assert download.status_code == 200
    assert download.headers["content-type"].startswith("application/json")
    disposition = download.headers["content-disposition"]
    assert disposition.startswith('attachment; filename="')
    assert isinstance(download.json(), dict)

    from app.models.portability import WorkspacePortabilityJob

    row = await db_session.get(WorkspacePortabilityJob, UUID(job["job_id"]))
    assert row is not None
    row.artifact_json = None
    await db_session.commit()
    gone = await client.get(f"{BASE}/jobs/{job['job_id']}/download", headers=_h(admin, org))
    assert gone.status_code == 409
    assert gone.json()["detail"] == "Artifact is not available"


@pytest.mark.asyncio
async def test_portability_routes_are_admin_only(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    member, org = await _principal(db_session, OrganizationRole.member)
    for path in ("/jobs", f"/jobs/{uuid4()}", f"/jobs/{uuid4()}/download"):
        assert (await client.get(BASE + path, headers=_h(member, org))).status_code == 403
    assert (
        await client.post(
            f"{BASE}/exports", json={"sections": ["collections"]}, headers=_h(member, org)
        )
    ).status_code == 403
