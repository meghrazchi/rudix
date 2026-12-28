"""Coverage for helpers and non-admin paths of app.interfaces.http.documents."""

import os
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
import pytest_asyncio
from fastapi import HTTPException
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr
from sqlalchemy.exc import ProgrammingError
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
from app.domains.documents.repositories.documents import DocumentRepository
from app.interfaces.http import documents as docs_http
from app.main import app
from app.models.document import Document
from app.models.document_version import DocumentVersion
from app.models.enums import DocumentStatus, OrganizationRole
from app.models.organization import Organization
from app.models.organization_member import OrganizationMember
from app.models.user import User


class _FakeDeleteTask:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    def delay(self, document_id: str, **kwargs: Any) -> SimpleNamespace:
        self.calls.append({"document_id": document_id, **kwargs})
        return SimpleNamespace(id=f"task-{len(self.calls)}")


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


async def _org_user(
    db: AsyncSession, role: OrganizationRole, org: Organization | None = None
) -> tuple[User, Organization]:
    if org is None:
        org = Organization(name="Cov Org", slug=f"cov-{uuid4().hex[:8]}")
        db.add(org)
        await db.flush()
    user = User(
        organization_id=org.id,
        external_auth_id=f"cov-{uuid4().hex[:8]}",
        email=f"cov-{uuid4().hex[:8]}@example.com",
        display_name="Cov User",
    )
    db.add(user)
    await db.flush()
    db.add(OrganizationMember(organization_id=org.id, user_id=user.id, role=role.value))
    await db.commit()
    return user, org


async def _doc(db: AsyncSession, org: Organization, user: User, status: DocumentStatus) -> Document:
    doc = await DocumentRepository().create_document(
        db,
        organization_id=org.id,
        uploaded_by_user_id=user.id,
        filename="cov.pdf",
        file_type="pdf",
        storage_bucket="documents",
        storage_object_key=f"cov/{uuid4()}.pdf",
        status=status.value,
    )
    await db.commit()
    return doc


def _headers(user: User, org: Organization) -> dict[str, str]:
    token = create_app_access_token(
        subject=user.external_auth_id, organization_id=str(org.id), expires_in_seconds=600
    )
    return {"Authorization": f"Bearer {token}", "X-Organization-ID": str(org.id)}


# --- pure helpers -----------------------------------------------------------


def test_principal_user_and_org_requires_organization() -> None:
    principal = SimpleNamespace(user_id=str(uuid4()), organization_id=None)
    with pytest.raises(HTTPException) as exc:
        docs_http._principal_user_and_org(principal)  # type: ignore[arg-type]
    assert exc.value.status_code == 403
    assert "organization" in exc.value.detail


def test_principal_user_and_org_rejects_malformed_ids() -> None:
    principal = SimpleNamespace(user_id="not-a-uuid", organization_id=str(uuid4()))
    with pytest.raises(HTTPException) as exc:
        docs_http._principal_user_and_org(principal)  # type: ignore[arg-type]
    assert exc.value.status_code == 403
    assert exc.value.detail == "Principal identity context is invalid"


def test_citation_preview_error_includes_request_id_only_when_present() -> None:
    with_id = docs_http._citation_preview_error(
        status_code=404, code="citation_not_found", message="m", request_id="rid-1"
    )
    without = docs_http._citation_preview_error(
        status_code=410, code="citation_deleted", message="m", request_id=None
    )
    assert with_id.status_code == 404
    assert with_id.detail == {"code": "citation_not_found", "message": "m", "request_id": "rid-1"}
    assert without.detail == {"code": "citation_deleted", "message": "m"}


def test_document_preview_url_quotes_components() -> None:
    url = docs_http._document_preview_url(document_id="a/b", chunk_id="c d", citation_id="e&f")
    assert url.endswith("/documents/a%2Fb?chunk_id=c%20d&citation=e%26f")


def test_request_id_prefers_state_then_header() -> None:
    state_req = SimpleNamespace(state=SimpleNamespace(request_id="from-state"), headers={})
    header_req = SimpleNamespace(
        state=SimpleNamespace(request_id="  "), headers={"x-request-id": "from-header"}
    )
    none_req = SimpleNamespace(state=SimpleNamespace(), headers={})
    assert docs_http._request_id_from_request(state_req) == "from-state"  # type: ignore[arg-type]
    assert docs_http._request_id_from_request(header_req) == "from-header"  # type: ignore[arg-type]
    assert docs_http._request_id_from_request(none_req) is None  # type: ignore[arg-type]


def test_chunk_preview_text_collapses_whitespace_and_truncates() -> None:
    assert docs_http._chunk_preview_text("a  b\n c") == "a b c"
    long = docs_http._chunk_preview_text("word " * 100, max_length=20)
    assert len(long) == 20
    assert long.endswith("…")


def test_safe_log_lines_filters_truncates_and_caps() -> None:
    assert docs_http._safe_log_lines("nope") == []
    lines = docs_http._safe_log_lines(["", "  ", "x" * 300, "b", "c", "d", "e"], max_lines=3)
    assert len(lines) == 3
    assert lines[0].endswith("…") and len(lines[0]) == 240
    assert lines[1:] == ["b", "c"]


@pytest.mark.parametrize(
    ("file_type", "expected"),
    [
        ("pdf", "application/pdf"),
        (
            "docx",
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        ),
        ("txt", "text/plain; charset=utf-8"),
        ("exe", "application/octet-stream"),
    ],
)
def test_download_media_type(file_type: str, expected: str) -> None:
    assert docs_http._download_media_type(file_type) == expected


def test_duration_from_event_prefers_recorded_then_computes() -> None:
    start = datetime(2026, 1, 1, tzinfo=UTC)
    recorded = SimpleNamespace(duration_ms=50, started_at=None, completed_at=None)
    computed = SimpleNamespace(
        duration_ms=None, started_at=start, completed_at=start + timedelta(seconds=2)
    )
    open_ended = SimpleNamespace(duration_ms=-1, started_at=start, completed_at=None)
    backwards = SimpleNamespace(
        duration_ms=None, started_at=start, completed_at=start - timedelta(seconds=2)
    )
    assert docs_http._duration_from_event(recorded) == 50  # type: ignore[arg-type]
    assert docs_http._duration_from_event(computed) == 2000  # type: ignore[arg-type]
    assert docs_http._duration_from_event(open_ended) is None  # type: ignore[arg-type]
    assert docs_http._duration_from_event(backwards) == 0  # type: ignore[arg-type]


def test_pipeline_tables_missing_detection() -> None:
    by_state = ProgrammingError("stmt", {}, SimpleNamespace(sqlstate="42P01"))  # type: ignore[arg-type]
    by_text = ProgrammingError("stmt", {}, Exception('relation "pipeline_events" does not exist'))
    other = ProgrammingError("stmt", {}, Exception("syntax error"))
    assert docs_http._is_pipeline_tables_missing_error(by_state) is True
    assert docs_http._is_pipeline_tables_missing_error(by_text) is True
    assert docs_http._is_pipeline_tables_missing_error(other) is False


def test_timeline_from_pipeline_groups_events_by_node() -> None:
    t0 = datetime(2026, 1, 1, tzinfo=UTC)
    doc = SimpleNamespace(id=uuid4())
    run = SimpleNamespace(id=uuid4(), pipeline_type="ingestion")
    events = [
        SimpleNamespace(
            node_name="extract",
            status="running",
            started_at=t0,
            completed_at=None,
            duration_ms=None,
            logs_json=["a"],
            outputs_json=None,
        ),
        SimpleNamespace(
            node_name="extract",
            status="completed",
            started_at=t0 + timedelta(seconds=1),
            completed_at=t0 + timedelta(seconds=3),
            duration_ms=None,
            logs_json=["done", "", "x" * 400],
            outputs_json={"pages": 2},
        ),
    ]
    empty = docs_http._build_lifecycle_timeline_from_pipeline(
        document=doc,  # type: ignore[arg-type]
        pipeline_run=run,  # type: ignore[arg-type]
        events=[],
    )
    assert empty == []
    steps = docs_http._build_lifecycle_timeline_from_pipeline(
        document=doc,  # type: ignore[arg-type]
        pipeline_run=run,  # type: ignore[arg-type]
        events=events,  # type: ignore[arg-type]
    )
    assert len(steps) == 1
    step = steps[0]
    assert step.step == "extract"
    assert step.status == "completed"
    assert step.started_at == t0
    assert step.completed_at == t0 + timedelta(seconds=3)
    assert step.duration_ms == 2000
    assert step.outputs == {"pages": 2}
    assert step.logs[0] == "done" and step.logs[1].endswith("…")


@pytest.mark.parametrize(
    ("status", "expected_last", "expected_state"),
    [
        (DocumentStatus.processing, "processing", "running"),
        (DocumentStatus.failed, "failed", "failed"),
        (DocumentStatus.deleting, "deleting", "running"),
        (DocumentStatus.deleted, "deleted", "completed"),
        (DocumentStatus.indexed, "ready_for_chat", "completed"),
    ],
)
def test_timeline_from_document_state_terminal_steps(
    status: DocumentStatus, expected_last: str, expected_state: str
) -> None:
    now = datetime(2026, 1, 1, tzinfo=UTC)
    steps = docs_http._build_lifecycle_timeline_from_document_state(
        document_id="d1",
        document_status=status.value,
        created_at=now,
        updated_at=now,
        page_count=2,
        chunk_count=3,
    )
    assert [s.step for s in steps[:2]] == ["uploaded", "virus_scan"]
    assert steps[-1].step == expected_last
    assert steps[-1].status == expected_state


def test_timeline_from_document_state_without_chunks_omits_index_steps() -> None:
    now = datetime(2026, 1, 1, tzinfo=UTC)
    steps = docs_http._build_lifecycle_timeline_from_document_state(
        document_id="d1",
        document_status=DocumentStatus.uploaded.value,
        created_at=now,
        updated_at=now,
        page_count=None,
        chunk_count=0,
    )
    assert [s.step for s in steps] == ["uploaded", "virus_scan"]


# --- HTTP paths -------------------------------------------------------------


@pytest.mark.asyncio
async def test_bulk_delete_member_gets_404_for_bad_unknown_or_foreign_ids(
    client: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = _FakeDeleteTask()
    monkeypatch.setattr(docs_http, "delete_document_task", fake)
    member, org = await _org_user(db_session, OrganizationRole.member)
    other_admin, other_org = await _org_user(db_session, OrganizationRole.admin)
    foreign = await _doc(db_session, other_org, other_admin, DocumentStatus.indexed)

    for ids in (["not-a-uuid"], [str(uuid4())], [str(foreign.id)]):
        response = await client.post(
            "/api/v1/documents/bulk-delete",
            json={"document_ids": ids},
            headers=_headers(member, org),
        )
        assert response.status_code == 404
    assert fake.calls == []


@pytest.mark.asyncio
async def test_bulk_delete_viewer_is_forbidden_without_delete_policy(
    client: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = _FakeDeleteTask()
    monkeypatch.setattr(docs_http, "delete_document_task", fake)
    admin, org = await _org_user(db_session, OrganizationRole.admin)
    viewer, _ = await _org_user(db_session, OrganizationRole.viewer, org)
    doc = await _doc(db_session, org, admin, DocumentStatus.indexed)

    response = await client.post(
        "/api/v1/documents/bulk-delete",
        json={"document_ids": [str(doc.id)]},
        headers=_headers(viewer, org),
    )
    assert response.status_code == 403
    assert "Insufficient permissions" in response.json()["detail"]
    assert fake.calls == []


@pytest.mark.asyncio
async def test_list_versions_returns_only_own_org_versions(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    admin, org = await _org_user(db_session, OrganizationRole.admin)
    other_admin, other_org = await _org_user(db_session, OrganizationRole.admin)
    doc = await _doc(db_session, org, admin, DocumentStatus.indexed)
    for number in (1, 2):
        db_session.add(
            DocumentVersion(
                document_id=doc.id,
                organization_id=org.id,
                version_number=number,
                change_reason="initial_upload" if number == 1 else "reindex",
                filename="cov.pdf",
                status="indexed",
                is_current=number == 2,
                created_by_user_id=admin.id,
                chunk_count=number,
            )
        )
    await db_session.commit()

    response = await client.get(
        f"/api/v1/documents/{doc.id}/versions", headers=_headers(admin, org)
    )
    assert response.status_code == 200
    body = response.json()
    assert body["document_id"] == str(doc.id)
    assert body["total"] == 2
    assert [v["version_number"] for v in body["items"]] == [2, 1]
    assert body["items"][0]["is_current"] is True
    assert body["items"][0]["created_by_user_id"] == str(admin.id)
    assert body["items"][1]["change_reason"] == "initial_upload"

    foreign = await client.get(
        f"/api/v1/documents/{doc.id}/versions", headers=_headers(other_admin, other_org)
    )
    assert foreign.status_code in {403, 404}
