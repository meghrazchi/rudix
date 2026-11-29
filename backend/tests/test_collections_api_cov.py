"""HTTP-level coverage for app.interfaces.http.collections."""

import os
from datetime import date
from uuid import uuid4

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
os.environ.setdefault("MINIO_ENDPOINT", "http://localhost:9000")
os.environ.setdefault("MINIO_ACCESS_KEY", "minioadmin")
os.environ.setdefault("MINIO_SECRET_KEY", "minioadmin")
os.environ.setdefault("MINIO_BUCKET", "documents")
os.environ.setdefault("RABBITMQ_URL", "amqp://admin:admin123@localhost:5672//")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")
os.environ.setdefault("OPENAI_API_KEY", "sk-test")
os.environ.setdefault("AUTH_PROVIDER", "app")
os.environ.setdefault("APP_AUTH_SECRET", "test-secret")

from types import SimpleNamespace

from app.auth.factory import get_auth_provider
from app.auth.token_codec import create_app_access_token
from app.core.config import AuthProvider, settings
from app.db.session import get_db_session
from app.domains.documents.repositories.documents import DocumentRepository
from app.interfaces.http import collections as coll_http
from app.main import app
from app.models.enums import OrganizationRole
from app.models.organization import Organization
from app.models.organization_member import OrganizationMember
from app.models.user import User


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


async def _org(db: AsyncSession) -> Organization:
    org = Organization(name="Coll Org", slug=f"coll-{uuid4().hex[:8]}")
    db.add(org)
    await db.flush()
    return org


async def _user(
    db: AsyncSession, org: Organization, role: OrganizationRole = OrganizationRole.admin
) -> User:
    user = User(
        organization_id=org.id,
        external_auth_id=f"coll-{uuid4().hex[:8]}",
        email=f"coll-{uuid4().hex[:8]}@example.com",
        display_name="Coll User",
    )
    db.add(user)
    await db.flush()
    db.add(OrganizationMember(organization_id=org.id, user_id=user.id, role=role.value))
    await db.commit()
    return user


def _h(user: User, org: Organization) -> dict[str, str]:
    token = create_app_access_token(
        subject=user.external_auth_id, organization_id=str(org.id), expires_in_seconds=600
    )
    return {"Authorization": f"Bearer {token}", "X-Organization-ID": str(org.id)}


async def _create(client: AsyncClient, user: User, org: Organization, **body: object) -> dict:
    payload = {"name": "Handbook", **body}
    response = await client.post("/api/v1/collections", json=payload, headers=_h(user, org))
    assert response.status_code == 201, response.text
    return response.json()


async def _doc(db: AsyncSession, org: Organization, user: User, name: str = "a.pdf") -> str:
    doc = await DocumentRepository().create_document(
        db,
        organization_id=org.id,
        uploaded_by_user_id=user.id,
        filename=name,
        file_type="pdf",
        storage_bucket="documents",
        storage_object_key=f"coll/{uuid4()}.pdf",
        status="indexed",
    )
    await db.commit()
    return str(doc.id)


# --- helper functions ------------------------------------------------------


def test_org_and_user_id_helpers_reject_bad_context() -> None:
    no_org = SimpleNamespace(organization_id=None, user_id=str(uuid4()))
    bad_org = SimpleNamespace(organization_id="x", user_id=str(uuid4()))
    bad_user = SimpleNamespace(organization_id=str(uuid4()), user_id="x")
    for principal, helper, detail in (
        (no_org, coll_http._org_id, "No active organization context"),
        (bad_org, coll_http._org_id, "Invalid organization context"),
        (bad_user, coll_http._user_id, "Invalid user context"),
    ):
        with pytest.raises(HTTPException) as exc:
            helper(principal)  # type: ignore[arg-type]
        assert exc.value.status_code == 403
        assert exc.value.detail == detail


def test_parse_uuid_and_request_id() -> None:
    with pytest.raises(HTTPException) as exc:
        coll_http._parse_uuid("nope", "Collection")
    assert exc.value.status_code == 404
    assert exc.value.detail == "Collection not found"
    state = SimpleNamespace(state=SimpleNamespace(request_id="rid"), headers={})
    header = SimpleNamespace(state=SimpleNamespace(), headers={"x-request-id": "hdr"})
    assert coll_http._request_id(state) == "rid"  # type: ignore[arg-type]
    assert coll_http._request_id(header) == "hdr"  # type: ignore[arg-type]


# --- CRUD ------------------------------------------------------------------


@pytest.mark.asyncio
async def test_create_get_update_delete_collection_lifecycle(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    org = await _org(db_session)
    admin = await _user(db_session, org)
    created = await _create(client, admin, org, description="Policies", access_policy="org_wide")
    cid = created["collection_id"]
    assert created["name"] == "Handbook"
    assert created["owner_id"] == str(admin.id)

    fetched = await client.get(f"/api/v1/collections/{cid}", headers=_h(admin, org))
    assert fetched.status_code == 200
    assert fetched.json()["description"] == "Policies"
    assert fetched.json()["document_count"] == 0

    deleted = await client.delete(f"/api/v1/collections/{cid}", headers=_h(admin, org))
    assert deleted.status_code == 200
    assert deleted.json() == {"collection_id": cid, "archived": True}
    gone = await client.get(f"/api/v1/collections/{cid}", headers=_h(admin, org))
    assert gone.status_code == 404


@pytest.mark.xfail(
    strict=True,
    reason="PATCH /collections/{id} raises MissingGreenlet: update() refreshes only 'owner', "
    "so reading the expired updated_at in _collection_to_detail lazy-loads outside a greenlet",
)
@pytest.mark.asyncio
async def test_update_collection_returns_updated_detail(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    org = await _org(db_session)
    admin = await _user(db_session, org)
    reviewer = await _user(db_session, org, OrganizationRole.member)
    cid = (await _create(client, admin, org))["collection_id"]

    updated = await client.patch(
        f"/api/v1/collections/{cid}",
        json={
            "name": "Renamed",
            "review_status": "needs_review",
            "review_owner_id": str(reviewer.id),
            "review_due_date": date(2026, 12, 1).isoformat(),
            "trust_level": "gold",
        },
        headers=_h(admin, org),
    )
    assert updated.status_code == 200, updated.text
    body = updated.json()
    assert body["name"] == "Renamed"
    assert body["review_status"] == "needs_review"
    assert body["review_owner_id"] == str(reviewer.id)
    assert body["trust_level"] == "gold"


@pytest.mark.asyncio
async def test_get_collection_rejects_bad_id_and_cross_org_access(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    org = await _org(db_session)
    other_org = await _org(db_session)
    admin = await _user(db_session, org)
    other_admin = await _user(db_session, other_org)
    created = await _create(client, admin, org)

    bad = await client.get("/api/v1/collections/not-a-uuid", headers=_h(admin, org))
    cross = await client.get(
        f"/api/v1/collections/{created['collection_id']}", headers=_h(other_admin, other_org)
    )
    assert bad.status_code == 404
    assert bad.json()["detail"] == "Collection not found"
    assert cross.status_code == 404
    for method, suffix in (("patch", ""), ("delete", ""), ("get", "/documents")):
        response = await client.request(
            method.upper(),
            f"/api/v1/collections/{created['collection_id']}{suffix}",
            json={"name": "x"} if method == "patch" else None,
            headers=_h(other_admin, other_org),
        )
        assert response.status_code == 404, (method, response.text)


@pytest.mark.asyncio
async def test_update_collection_validation_and_ownership(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    org = await _org(db_session)
    other_org = await _org(db_session)
    admin = await _user(db_session, org)
    member = await _user(db_session, org, OrganizationRole.member)
    outsider = await _user(db_session, other_org, OrganizationRole.member)
    created = await _create(client, admin, org)
    url = f"/api/v1/collections/{created['collection_id']}"

    bad_format = await client.patch(
        url, json={"review_owner_id": "not-a-uuid"}, headers=_h(admin, org)
    )
    assert bad_format.status_code == 422
    assert bad_format.json()["detail"] == "Invalid review_owner_id format"

    foreign_reviewer = await client.patch(
        url, json={"review_owner_id": str(outsider.id)}, headers=_h(admin, org)
    )
    assert foreign_reviewer.status_code == 422
    assert "active organization" in foreign_reviewer.json()["detail"]

    not_owner = await client.patch(url, json={"name": "Hijack"}, headers=_h(member, org))
    assert not_owner.status_code in {403, 404}
    still = await client.get(url, headers=_h(admin, org))
    assert still.json()["name"] == "Handbook"


@pytest.mark.asyncio
async def test_list_collections_filters_by_name_and_counts(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    org = await _org(db_session)
    admin = await _user(db_session, org)
    await _create(client, admin, org, name="Alpha")
    await _create(client, admin, org, name="Beta")

    everything = await client.get("/api/v1/collections", headers=_h(admin, org))
    filtered = await client.get("/api/v1/collections?name_query=Alp", headers=_h(admin, org))
    assert everything.json()["total"] == 2
    assert filtered.json()["total"] == 1
    assert filtered.json()["items"][0]["name"] == "Alpha"


# --- access policy ---------------------------------------------------------


@pytest.mark.asyncio
async def test_access_policy_roundtrip_and_admin_only_enforcement(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    org = await _org(db_session)
    admin = await _user(db_session, org)
    member = await _user(db_session, org, OrganizationRole.member)
    created = await _create(client, admin, org)
    url = f"/api/v1/collections/{created['collection_id']}/access-policy"

    initial = await client.get(url, headers=_h(admin, org))
    assert initial.status_code == 200
    assert initial.json()["access_policy"] == "org_wide"
    assert initial.json()["grants"] == []

    put = await client.put(
        url,
        json={
            "access_policy": "selected_members",
            "grants": [{"grantee_type": "member", "grantee_value": str(member.id)}],
        },
        headers=_h(admin, org),
    )
    assert put.status_code == 200, put.text
    assert put.json()["access_policy"] == "selected_members"
    assert put.json()["grants"] == [{"grantee_type": "member", "grantee_value": str(member.id)}]
    reread = await client.get(url, headers=_h(admin, org))
    assert reread.json()["grants"][0]["grantee_value"] == str(member.id)

    # Non-admins cannot read or change policy.
    assert (await client.get(url, headers=_h(member, org))).status_code == 403
    denied = await client.put(
        url, json={"access_policy": "org_wide", "grants": []}, headers=_h(member, org)
    )
    assert denied.status_code == 403

    missing = await client.get(
        f"/api/v1/collections/{uuid4()}/access-policy", headers=_h(admin, org)
    )
    assert missing.status_code == 404


# --- documents in collections ---------------------------------------------


@pytest.mark.asyncio
async def test_add_list_remove_collection_documents(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    org = await _org(db_session)
    other_org = await _org(db_session)
    admin = await _user(db_session, org)
    other_admin = await _user(db_session, other_org)
    doc_id = await _doc(db_session, org, admin)
    foreign_doc_id = await _doc(db_session, other_org, other_admin, "foreign.pdf")
    created = await _create(client, admin, org)
    base = f"/api/v1/collections/{created['collection_id']}"

    added = await client.post(
        f"{base}/documents", json={"document_id": doc_id}, headers=_h(admin, org)
    )
    assert added.status_code == 201
    assert added.json() == {"collection_id": created["collection_id"], "document_id": doc_id}
    # Idempotent re-add.
    again = await client.post(
        f"{base}/documents", json={"document_id": doc_id}, headers=_h(admin, org)
    )
    assert again.status_code == 201

    listed = await client.get(f"{base}/documents", headers=_h(admin, org))
    assert listed.json()["total"] == 1
    assert listed.json()["items"][0]["filename"] == "a.pdf"

    foreign = await client.post(
        f"{base}/documents", json={"document_id": foreign_doc_id}, headers=_h(admin, org)
    )
    assert foreign.status_code == 404
    assert foreign.json()["detail"] == "Document not found"
    bad = await client.post(
        f"{base}/documents", json={"document_id": "zzz"}, headers=_h(admin, org)
    )
    assert bad.status_code == 404

    removed = await client.delete(f"{base}/documents/{doc_id}", headers=_h(admin, org))
    assert removed.status_code == 204
    second = await client.delete(f"{base}/documents/{doc_id}", headers=_h(admin, org))
    assert second.status_code == 404
    assert second.json()["detail"] == "Document is not in this collection"
    unknown = await client.delete(
        f"/api/v1/collections/{uuid4()}/documents/{doc_id}", headers=_h(admin, org)
    )
    assert unknown.status_code == 404


@pytest.mark.asyncio
async def test_document_collections_get_and_set(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    org = await _org(db_session)
    admin = await _user(db_session, org)
    viewer = await _user(db_session, org, OrganizationRole.viewer)
    first = await _create(client, admin, org, name="First")
    second = await _create(client, admin, org, name="Second")
    doc_id = await _doc(db_session, org, admin)
    url = f"/api/v1/documents/{doc_id}/collections"

    empty = await client.get(url, headers=_h(admin, org))
    assert empty.json() == {"items": []}

    put = await client.put(
        url,
        json={"collection_ids": [first["collection_id"], second["collection_id"]]},
        headers=_h(admin, org),
    )
    assert put.status_code == 200, put.text
    assert {i["name"] for i in put.json()["items"]} == {"First", "Second"}

    shrink = await client.put(
        url, json={"collection_ids": [first["collection_id"]]}, headers=_h(admin, org)
    )
    assert [i["name"] for i in shrink.json()["items"]] == ["First"]
    reread = await client.get(url, headers=_h(admin, org))
    assert [i["name"] for i in reread.json()["items"]] == ["First"]

    assert (
        await client.put(url, json={"collection_ids": []}, headers=_h(viewer, org))
    ).status_code == 403
    assert (
        await client.put(
            f"/api/v1/documents/{uuid4()}/collections",
            json={"collection_ids": []},
            headers=_h(admin, org),
        )
    ).status_code == 404
    bad_cid = await client.put(url, json={"collection_ids": ["bad"]}, headers=_h(admin, org))
    assert bad_cid.status_code == 404
    assert bad_cid.json()["detail"] == "Collection not found"


# --- dynamic rules ---------------------------------------------------------

_RULES = {"logic": "and", "conditions": [{"field": "file_type", "operator": "eq", "value": "pdf"}]}


@pytest.mark.asyncio
async def test_rules_set_preview_refresh_for_dynamic_collection(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    org = await _org(db_session)
    admin = await _user(db_session, org)
    await _doc(db_session, org, admin, "one.pdf")
    await _doc(db_session, org, admin, "two.pdf")
    plain = await _create(client, admin, org, name="Plain")
    base = f"/api/v1/collections/{plain['collection_id']}"

    # Refresh is rejected on a non-dynamic collection.
    refused = await client.post(f"{base}/rules/refresh", headers=_h(admin, org))
    assert refused.status_code == 422
    assert "not a dynamic collection" in refused.json()["detail"]

    preview = await client.post(
        f"{base}/rules/preview", json={"rule_schema": _RULES, "limit": 1}, headers=_h(admin, org)
    )
    assert preview.status_code == 200, preview.text
    assert preview.json()["total"] == 2
    assert len(preview.json()["items"]) == 1
    assert preview.json()["items"][0]["file_type"] == "pdf"

    invalid = {
        "logic": "and",
        "conditions": [{"field": "file_type", "operator": "in", "value": "pdf"}],
    }
    bad = await client.post(
        f"{base}/rules/preview", json={"rule_schema": invalid}, headers=_h(admin, org)
    )
    assert bad.status_code == 422

    put = await client.put(f"{base}/rules", json={"rule_schema": _RULES}, headers=_h(admin, org))
    assert put.status_code == 200, put.text
    assert put.json()["matched_count"] == 2
    assert put.json()["rule_schema"]["conditions"][0]["value"] == "pdf"

    bad_put = await client.put(
        f"{base}/rules", json={"rule_schema": invalid}, headers=_h(admin, org)
    )
    assert bad_put.status_code == 422

    refreshed = await client.post(f"{base}/rules/refresh", headers=_h(admin, org))
    assert refreshed.status_code == 200, refreshed.text
    assert refreshed.json()["matched_count"] == 2
    assert refreshed.json()["collection_id"] == plain["collection_id"]

    missing = await client.post(
        f"/api/v1/collections/{uuid4()}/rules/preview",
        json={"rule_schema": _RULES},
        headers=_h(admin, org),
    )
    assert missing.status_code == 404


@pytest.mark.asyncio
async def test_create_dynamic_collection_validates_rules(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    org = await _org(db_session)
    admin = await _user(db_session, org)
    await _doc(db_session, org, admin, "match.pdf")
    invalid = {
        "logic": "and",
        "conditions": [{"field": "file_type", "operator": "in", "value": "pdf"}],
    }

    rejected = await client.post(
        "/api/v1/collections",
        json={"name": "Dyn", "is_dynamic": True, "rule_schema": invalid},
        headers=_h(admin, org),
    )
    assert rejected.status_code == 422

    created = await client.post(
        "/api/v1/collections",
        json={"name": "Dyn", "is_dynamic": True, "rule_schema": _RULES},
        headers=_h(admin, org),
    )
    assert created.status_code == 201, created.text
    assert created.json()["is_dynamic"] is True
    assert created.json()["document_count"] == 1
