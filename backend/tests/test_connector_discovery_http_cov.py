"""HTTP-level coverage for connector source discovery."""

import os
from types import SimpleNamespace
from typing import Any, ClassVar
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from fastapi import HTTPException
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
from app.domains.connectors.repositories import connectors as connectors_repo_module
from app.domains.connectors.services.connector_service import ConnectorPlatformDisabledError
from app.interfaces.http import connector_discovery as discovery
from app.main import app
from app.models.enums import OrganizationRole
from app.models.organization import Organization
from app.models.organization_member import OrganizationMember
from app.models.user import User

PROVIDER = "microsoft-sharepoint-onedrive"
SITE = {"provider_source_id": "site-1", "name": "Intranet", "source_type": "site"}
DRIVE = {"provider_source_id": "drive-1", "name": "Docs", "source_type": "drive"}
FOLDER = {"provider_source_id": "folder-1", "name": "HR", "source_type": "folder"}


class FakeAdapter:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def discover_sites(self, **kw: Any) -> tuple[list[dict[str, Any]], dict[str, Any], bool]:
        self.calls.append(("sites", kw))
        return [SITE], {"page": 2}, True

    async def discover_site_drives(self, **kw: Any) -> list[dict[str, Any]]:
        self.calls.append(("site_drives", kw))
        return [DRIVE]

    async def discover_my_drives(self, **kw: Any) -> list[dict[str, Any]]:
        self.calls.append(("my_drives", kw))
        return [DRIVE, DRIVE | {"provider_source_id": "drive-2"}]

    async def discover_drive_children(self, **kw: Any) -> list[dict[str, Any]]:
        self.calls.append(("children", kw))
        return [FOLDER]


class FakeRepo:
    known: ClassVar[set[UUID]] = set()

    async def get_connection(
        self, session: Any, *, organization_id: UUID, connection_id: UUID
    ) -> Any:
        return SimpleNamespace(id=connection_id) if connection_id in FakeRepo.known else None


class FakeVault:
    available = True

    def __init__(self, repository: Any) -> None:
        self.repository = repository

    async def load_current(self, session: Any, **kw: Any) -> tuple[Any, Any]:
        if not FakeVault.available:
            raise RuntimeError("secret store offline: token=abc")
        return None, SimpleNamespace(access_token="tok-123")


class FakeRegistry:
    def __init__(self, adapter: FakeAdapter) -> None:
        self.adapter = adapter

    def require(self, key: str) -> FakeAdapter:
        return self.adapter


@pytest.fixture
def adapter(monkeypatch: pytest.MonkeyPatch) -> FakeAdapter:
    fake = FakeAdapter()
    FakeRepo.known = set()
    FakeVault.available = True
    monkeypatch.setattr(connectors_repo_module, "ConnectorRepository", FakeRepo)
    monkeypatch.setattr(discovery, "ConnectorCredentialVault", FakeVault)
    monkeypatch.setattr(discovery, "default_sync_adapter_registry", FakeRegistry(fake))
    return fake


@pytest_asyncio.fixture
async def client(monkeypatch: pytest.MonkeyPatch, db_session: AsyncSession) -> AsyncClient:
    monkeypatch.setattr(settings, "auth_provider", AuthProvider.app)
    monkeypatch.setattr(settings, "app_auth_secret", SecretStr("test-secret"))
    monkeypatch.setattr(settings, "app_auth_issuer", "rudix-test")
    monkeypatch.setattr(settings, "app_auth_audience", "rudix-test-audience")
    monkeypatch.setattr(settings, "rate_limit_enabled", False)
    monkeypatch.setattr(discovery, "ensure_connector_platform_enabled", lambda: None)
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
    org = Organization(name="Disc Cov", slug=f"dc-{uuid4().hex[:8]}")
    db.add(org)
    await db.flush()
    user = User(
        organization_id=org.id,
        external_auth_id=f"dc-{uuid4().hex[:8]}",
        email=f"dc-{uuid4().hex[:8]}@example.com",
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


def _url(connection_id: UUID, scope: str, provider: str = PROVIDER) -> str:
    return f"/api/v1/connectors/connections/{connection_id}/providers/{provider}/discover/{scope}"


# --- helpers ---------------------------------------------------------------


def test_decode_cursor_accepts_objects_only() -> None:
    assert discovery._decode_cursor(None) == {}
    assert discovery._decode_cursor("") == {}
    assert discovery._decode_cursor('{"page": 3}') == {"page": 3}
    for bad, detail in (
        ("{not json", "cursor must be valid JSON"),
        ("[1, 2]", "cursor must decode to an object"),
    ):
        with pytest.raises(HTTPException) as exc:
            discovery._decode_cursor(bad)
        assert (exc.value.status_code, exc.value.detail) == (400, detail)


def test_platform_guard_maps_disabled_to_503(monkeypatch: pytest.MonkeyPatch) -> None:
    def _off() -> None:
        raise ConnectorPlatformDisabledError("off")

    monkeypatch.setattr(discovery, "ensure_connector_platform_enabled", _off)
    with pytest.raises(HTTPException) as exc:
        discovery._require_connector_platform_enabled()
    assert (exc.value.status_code, exc.value.detail) == (503, "off")


def test_encode_source_items_reports_total_and_paging() -> None:
    response = discovery._encode_source_items([SITE, DRIVE], next_cursor={"p": 1}, has_more=True)
    assert response.total == 2
    assert response.next_cursor == {"p": 1}
    assert response.has_more is True
    assert response.items[0].source_type == "site"


# --- endpoint --------------------------------------------------------------


@pytest.mark.asyncio
async def test_discover_sites_passes_token_page_size_and_cursor(
    client: AsyncClient, db_session: AsyncSession, adapter: FakeAdapter
) -> None:
    admin, org = await _principal(db_session)
    conn = uuid4()
    FakeRepo.known = {conn}

    response = await client.get(
        _url(conn, " Sites ") + '?cursor={"page":1}&page_size=5', headers=_h(admin, org)
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["items"][0]["provider_source_id"] == "site-1"
    assert body["next_cursor"] == {"page": 2}
    assert body["has_more"] is True
    assert adapter.calls == [
        ("sites", {"access_token": "tok-123", "page_size": 5, "cursor": {"page": 1}})
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize("scope", ["drives", "libraries"])
async def test_discover_drives_uses_site_when_given_else_my_drives(
    client: AsyncClient, db_session: AsyncSession, adapter: FakeAdapter, scope: str
) -> None:
    admin, org = await _principal(db_session)
    conn = uuid4()
    FakeRepo.known = {conn}

    mine = await client.get(_url(conn, scope), headers=_h(admin, org))
    scoped = await client.get(_url(conn, scope) + "?site_id=site-9", headers=_h(admin, org))
    assert mine.json()["total"] == 2
    assert scoped.json()["total"] == 1
    assert [name for name, _ in adapter.calls] == ["my_drives", "site_drives"]
    assert adapter.calls[1][1] == {"access_token": "tok-123", "site_id": "site-9"}


@pytest.mark.asyncio
async def test_discover_folders_requires_drive_id(
    client: AsyncClient, db_session: AsyncSession, adapter: FakeAdapter
) -> None:
    admin, org = await _principal(db_session)
    conn = uuid4()
    FakeRepo.known = {conn}

    missing = await client.get(_url(conn, "folders"), headers=_h(admin, org))
    assert missing.status_code == 400
    assert missing.json()["detail"] == "drive_id is required when discovering folders"

    ok = await client.get(
        _url(conn, "folders") + "?drive_id=drive-1&folder_id=root", headers=_h(admin, org)
    )
    assert ok.status_code == 200
    assert ok.json()["items"][0]["name"] == "HR"
    assert adapter.calls == [
        (
            "children",
            {"access_token": "tok-123", "drive_id": "drive-1", "folder_id": "root"},
        )
    ]


@pytest.mark.asyncio
async def test_discover_rejects_bad_requests_without_calling_provider(
    client: AsyncClient, db_session: AsyncSession, adapter: FakeAdapter
) -> None:
    admin, org = await _principal(db_session)
    member, member_org = await _principal(db_session, OrganizationRole.member)
    conn = uuid4()
    FakeRepo.known = {conn}

    unknown_provider = await client.get(_url(conn, "sites", "nope"), headers=_h(admin, org))
    assert unknown_provider.status_code == 404
    assert unknown_provider.json()["detail"] == "Provider not found: 'nope'"

    wrong_provider = await client.get(_url(conn, "sites", "confluence"), headers=_h(admin, org))
    assert wrong_provider.status_code == 400
    assert "only implemented for Microsoft" in wrong_provider.json()["detail"]

    unknown_connection = await client.get(_url(uuid4(), "sites"), headers=_h(admin, org))
    assert unknown_connection.status_code == 404
    assert unknown_connection.json()["detail"] == "Connector connection not found"

    bad_scope = await client.get(_url(conn, "teams"), headers=_h(admin, org))
    assert bad_scope.status_code == 400
    assert bad_scope.json()["detail"] == "scope must be one of: sites, drives, libraries, folders"

    bad_cursor = await client.get(_url(conn, "sites") + "?cursor=%5B%5D", headers=_h(admin, org))
    assert bad_cursor.status_code == 400

    forbidden = await client.get(_url(conn, "sites"), headers=_h(member, member_org))
    assert forbidden.status_code == 403
    assert adapter.calls == []


@pytest.mark.asyncio
async def test_discover_hides_credential_failure_details(
    client: AsyncClient, db_session: AsyncSession, adapter: FakeAdapter
) -> None:
    admin, org = await _principal(db_session)
    conn = uuid4()
    FakeRepo.known = {conn}
    FakeVault.available = False

    response = await client.get(_url(conn, "sites"), headers=_h(admin, org))
    assert response.status_code == 400
    assert response.json()["detail"] == "Connector credential is not available for discovery"
    assert "abc" not in response.text
    assert adapter.calls == []
