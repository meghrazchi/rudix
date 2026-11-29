"""Error and edge paths of the metadata taxonomy routes."""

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
os.environ.setdefault("MINIO_ENDPOINT", "http://localhost:9000")
os.environ.setdefault("MINIO_ACCESS_KEY", "minioadmin")
os.environ.setdefault("MINIO_SECRET_KEY", "minioadmin")
os.environ.setdefault("MINIO_BUCKET", "documents")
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

FIELDS = "/api/v1/admin/metadata/fields"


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
    org = Organization(name="Meta Cov", slug=f"mc-{uuid4().hex[:8]}")
    db.add(org)
    await db.flush()
    user = User(
        organization_id=org.id,
        external_auth_id=f"mc-{uuid4().hex[:8]}",
        email=f"mc-{uuid4().hex[:8]}@example.com",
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


async def _field(client: AsyncClient, user: User, org: Organization, **body: object) -> dict:
    payload = {"name": "region", "display_name": "Region", "field_type": "text", **body}
    response = await client.post(FIELDS, json=payload, headers=_h(user, org))
    assert response.status_code == 201, response.text
    return response.json()


@pytest.mark.asyncio
async def test_duplicate_field_name_conflicts_within_org_only(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    admin, org = await _principal(db_session)
    other_admin, other_org = await _principal(db_session)
    await _field(client, admin, org)

    duplicate = await client.post(
        FIELDS,
        json={"name": "region", "display_name": "Again", "field_type": "text"},
        headers=_h(admin, org),
    )
    assert duplicate.status_code == 409
    assert duplicate.json()["detail"] == "A metadata field named 'region' already exists"

    other = await client.post(
        FIELDS,
        json={"name": "region", "display_name": "Region", "field_type": "text"},
        headers=_h(other_admin, other_org),
    )
    assert other.status_code == 201


@pytest.mark.asyncio
async def test_field_routes_return_404_for_unknown_or_foreign_fields(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    admin, org = await _principal(db_session)
    other_admin, other_org = await _principal(db_session)
    foreign = await _field(client, other_admin, other_org)
    headers = _h(admin, org)

    for field_id in (str(uuid4()), foreign["field_id"]):
        url = f"{FIELDS}/{field_id}"
        assert (await client.get(url, headers=headers)).status_code == 404
        assert (
            await client.patch(url, json={"display_name": "x"}, headers=headers)
        ).status_code == 404
        assert (await client.delete(url, headers=headers)).status_code == 404
        suggest = await client.get(f"{url}/suggest", headers=headers)
        assert suggest.status_code == 404
        assert suggest.json()["detail"] == "Metadata field not found"

    still_there = await client.get(
        f"{FIELDS}/{foreign['field_id']}", headers=_h(other_admin, other_org)
    )
    assert still_there.status_code == 200


@pytest.mark.asyncio
async def test_patch_rejects_allowed_values_for_non_select_fields(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    admin, org = await _principal(db_session)
    text_field = await _field(client, admin, org)
    select_field = await _field(
        client, admin, org, name="tier", field_type="select", allowed_values=["a", "b"]
    )

    rejected = await client.patch(
        f"{FIELDS}/{text_field['field_id']}",
        json={"allowed_values": ["x"]},
        headers=_h(admin, org),
    )
    assert rejected.status_code == 422
    assert (
        rejected.json()["detail"] == "allowed_values is only valid for select/multi_select fields"
    )

    accepted = await client.patch(
        f"{FIELDS}/{select_field['field_id']}",
        json={"allowed_values": ["a", "b", "c"], "is_active": True},
        headers=_h(admin, org),
    )
    assert accepted.status_code == 200
    assert accepted.json()["allowed_values"] == ["a", "b", "c"]


@pytest.mark.asyncio
async def test_suggest_hides_deactivated_fields(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    admin, org = await _principal(db_session)
    field = await _field(
        client, admin, org, name="tier", field_type="select", allowed_values=["alpha", "beta"]
    )
    url = f"{FIELDS}/{field['field_id']}/suggest"

    ok = await client.get(url + "?prefix=al", headers=_h(admin, org))
    assert ok.status_code == 200
    assert ok.json()["suggestions"] == ["alpha"]

    await client.patch(
        f"{FIELDS}/{field['field_id']}", json={"is_active": False}, headers=_h(admin, org)
    )
    hidden = await client.get(url, headers=_h(admin, org))
    assert hidden.status_code == 404


@pytest.mark.asyncio
async def test_filter_documents_validates_filter_format(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    viewer, org = await _principal(db_session, OrganizationRole.viewer)
    url = "/api/v1/admin/metadata/filter-documents"

    empty = await client.get(url, headers=_h(viewer, org))
    assert empty.status_code == 200
    assert empty.json() == {"document_ids": []}

    bad = await client.get(url + "?filter=no-colon-here", headers=_h(viewer, org))
    assert bad.status_code == 422
    assert (
        bad.json()["detail"] == "Invalid filter format 'no-colon-here'. Expected 'field_id:value'."
    )


@pytest.mark.asyncio
async def test_bulk_set_skips_malformed_document_ids_and_reports_them(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    admin, org = await _principal(db_session)
    field = await _field(client, admin, org)

    response = await client.post(
        "/api/v1/admin/metadata/bulk-set",
        json={
            "document_ids": ["not-a-uuid"],
            "values": [{"field_id": field["field_id"], "value": "emea"}],
        },
        headers=_h(admin, org),
    )
    assert response.status_code == 200, response.text
    assert response.json() == {
        "updated": 0,
        "skipped": 1,
        "errors": ["Invalid document_id: not-a-uuid"],
    }

    unknown_field = await client.post(
        "/api/v1/admin/metadata/bulk-set",
        json={
            "document_ids": [str(uuid4())],
            "values": [{"field_id": str(uuid4()), "value": "x"}],
        },
        headers=_h(admin, org),
    )
    assert unknown_field.json()["skipped"] == 1
    assert "not found" in unknown_field.json()["errors"][0]


@pytest.mark.xfail(
    strict=True,
    reason="metadata_service.py:97 validate_and_save_document_values never checks that the "
    "document exists in the caller's organization, so metadata is written for unknown/foreign "
    "documents",
)
@pytest.mark.asyncio
async def test_bulk_set_skips_documents_outside_the_organization(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    admin, org = await _principal(db_session)
    field = await _field(client, admin, org)

    response = await client.post(
        "/api/v1/admin/metadata/bulk-set",
        json={
            "document_ids": [str(uuid4())],
            "values": [{"field_id": field["field_id"], "value": "emea"}],
        },
        headers=_h(admin, org),
    )
    assert response.status_code == 200
    assert response.json()["updated"] == 0
    assert response.json()["skipped"] == 1


@pytest.mark.asyncio
async def test_metadata_audit_requires_admin_and_is_org_scoped(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    admin, org = await _principal(db_session)
    member, member_org = await _principal(db_session, OrganizationRole.member)
    doc_id = uuid4()

    empty = await client.get(f"/api/v1/documents/{doc_id}/metadata/audit", headers=_h(admin, org))
    assert empty.status_code == 200
    assert empty.json()["total"] == 0
    assert empty.json()["items"] == []
    forbidden = await client.get(
        f"/api/v1/documents/{doc_id}/metadata/audit", headers=_h(member, member_org)
    )
    assert forbidden.status_code == 403
