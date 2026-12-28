import os
from contextlib import asynccontextmanager
from typing import Any
from uuid import uuid4

import pytest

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

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.document import Document
from app.models.user import User
from app.workers import async_runtime, email_helper, email_tasks


@pytest.fixture
def dispatched(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    calls: list[dict[str, Any]] = []
    monkeypatch.setattr(email_tasks, "dispatch_email", lambda **kw: calls.append(kw))
    monkeypatch.setattr(settings, "email_enabled", True)
    return calls


def _patch_run_async(monkeypatch: pytest.MonkeyPatch, results: list[Any]) -> None:
    """Replace run_async: close the coroutine, hand back queued results (or raise)."""

    def fake(coro: Any) -> Any:
        coro.close()
        item = results.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    monkeypatch.setattr(async_runtime, "run_async", fake)


def test_parse_optional_uuid() -> None:
    value = uuid4()
    assert email_helper._parse_optional_uuid(str(value)) == value
    assert email_helper._parse_optional_uuid(None) is None
    assert email_helper._parse_optional_uuid("") is None
    assert email_helper._parse_optional_uuid("not-a-uuid") is None


@pytest.mark.asyncio
async def test_lookup_helpers_query_database(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    user = User(email="owner@example.com")
    doc = Document(
        organization_id=uuid4(),
        filename="report.pdf",
        file_type="pdf",
        storage_bucket="b",
        storage_object_key="k",
    )
    db_session.add_all([user, doc])
    await db_session.commit()

    @asynccontextmanager
    async def factory() -> Any:
        yield db_session

    import app.db.session as session_module

    monkeypatch.setattr(session_module, "SessionLocal", factory)

    assert await email_helper._lookup_user_email_async(user.id) == "owner@example.com"
    assert await email_helper._lookup_user_email_async(uuid4()) is None
    assert await email_helper._lookup_document_name_async(str(doc.id)) == "report.pdf"
    assert await email_helper._lookup_document_name_async(str(uuid4())) is None
    assert await email_helper._lookup_document_name_async("garbage") is None


def test_upload_failure_noop_when_disabled(
    monkeypatch: pytest.MonkeyPatch, dispatched: list[dict[str, Any]]
) -> None:
    monkeypatch.setattr(settings, "email_enabled", False)
    email_helper.emit_upload_failure_email(
        organization_id=str(uuid4()), user_id=str(uuid4()), document_id=str(uuid4())
    )
    assert dispatched == []


def test_upload_failure_requires_valid_org_and_user(dispatched: list[dict[str, Any]]) -> None:
    email_helper.emit_upload_failure_email(
        organization_id=None, user_id=str(uuid4()), document_id=None
    )
    email_helper.emit_upload_failure_email(
        organization_id=str(uuid4()), user_id="bad", document_id=None
    )
    assert dispatched == []


def test_upload_failure_dispatches_with_document_link(
    monkeypatch: pytest.MonkeyPatch, dispatched: list[dict[str, Any]]
) -> None:
    org, user, doc = uuid4(), uuid4(), uuid4()
    _patch_run_async(monkeypatch, ["a@example.com", "report.pdf"])
    email_helper.emit_upload_failure_email(
        organization_id=str(org),
        user_id=str(user),
        document_id=str(doc),
        error_summary="parse error",
    )
    assert len(dispatched) == 1
    call = dispatched[0]
    assert call["recipient_email"] == "a@example.com"
    assert call["organization_id"] == str(org) and call["user_id"] == str(user)
    assert call["event_type"] == "upload_failed"
    ctx = call["template_context"]
    assert ctx["document_name"] == "report.pdf"
    assert ctx["error_summary"] == "parse error"
    assert ctx["document_url"].endswith(f"/documents?highlight={doc}")


def test_upload_failure_without_document_uses_unknown(
    monkeypatch: pytest.MonkeyPatch, dispatched: list[dict[str, Any]]
) -> None:
    _patch_run_async(monkeypatch, ["a@example.com"])
    email_helper.emit_upload_failure_email(
        organization_id=str(uuid4()), user_id=str(uuid4()), document_id=None
    )
    ctx = dispatched[0]["template_context"]
    assert ctx["document_name"] == "Unknown" and ctx["document_url"] is None


def test_upload_failure_falls_back_to_document_id_when_name_missing(
    monkeypatch: pytest.MonkeyPatch, dispatched: list[dict[str, Any]]
) -> None:
    doc = str(uuid4())
    _patch_run_async(monkeypatch, ["a@example.com", None])
    email_helper.emit_upload_failure_email(
        organization_id=str(uuid4()), user_id=str(uuid4()), document_id=doc
    )
    assert dispatched[0]["template_context"]["document_name"] == doc


def test_upload_failure_swallows_lookup_errors_and_missing_recipient(
    monkeypatch: pytest.MonkeyPatch, dispatched: list[dict[str, Any]]
) -> None:
    _patch_run_async(monkeypatch, [RuntimeError("db down")])
    email_helper.emit_upload_failure_email(
        organization_id=str(uuid4()), user_id=str(uuid4()), document_id=str(uuid4())
    )
    _patch_run_async(monkeypatch, [None, None])
    email_helper.emit_upload_failure_email(
        organization_id=str(uuid4()), user_id=str(uuid4()), document_id=str(uuid4())
    )
    assert dispatched == []


def test_connector_failure_noop_paths(
    monkeypatch: pytest.MonkeyPatch, dispatched: list[dict[str, Any]]
) -> None:
    email_helper.emit_connector_sync_failure_email(organization_id=None, user_id=None)
    _patch_run_async(monkeypatch, [RuntimeError("x")])
    email_helper.emit_connector_sync_failure_email(
        organization_id=str(uuid4()), user_id=str(uuid4())
    )
    _patch_run_async(monkeypatch, [None])
    email_helper.emit_connector_sync_failure_email(
        organization_id=str(uuid4()), user_id=str(uuid4())
    )
    monkeypatch.setattr(settings, "email_enabled", False)
    email_helper.emit_connector_sync_failure_email(
        organization_id=str(uuid4()), user_id=str(uuid4())
    )
    assert dispatched == []


def test_connector_failure_dispatches(
    monkeypatch: pytest.MonkeyPatch, dispatched: list[dict[str, Any]]
) -> None:
    _patch_run_async(monkeypatch, ["a@example.com"])
    email_helper.emit_connector_sync_failure_email(
        organization_id=str(uuid4()),
        user_id=str(uuid4()),
        connector_name="Drive",
        error_summary="403",
        failed_at="2026-01-01",
    )
    call = dispatched[0]
    assert call["event_type"] == "connector_sync_failed"
    assert call["subject"] == "Connector sync failed: Drive"
    assert call["template_context"]["connector_url"].endswith("/admin/connectors")
    assert call["template_context"]["error_summary"] == "403"

    _patch_run_async(monkeypatch, ["a@example.com"])
    email_helper.emit_connector_sync_failure_email(
        organization_id=str(uuid4()), user_id=str(uuid4())
    )
    assert dispatched[1]["subject"] == "Connector sync failed: connector"
