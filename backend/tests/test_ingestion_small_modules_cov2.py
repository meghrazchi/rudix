"""Small branches of the ingestion worker modules (coverage round 2)."""

from __future__ import annotations

from contextlib import asynccontextmanager
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import pytest
from ingestion_golden_support import (
    FakeEmbeddings,  # noqa: F401  (sets the strict-settings environment first)
)
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.document import Document
from app.models.organization import Organization
from app.models.user import User
from app.workers import document_tasks
from app.workers.base_task import PermanentTaskError, TenantMismatchError, TransientTaskError
from app.workers.celery_app import celery_app
from app.workers.ingestion import backfill, chain, dispatch, reindex, task_base, tenant
from app.workers.ingestion import documents as documents_module


def session_factory(session: Any) -> Any:
    @asynccontextmanager
    async def factory() -> Any:
        yield session

    return factory


# --------------------------------------------------------------------- backfill


class PagedRepository:
    def __init__(self, pages: list[list[Any]]) -> None:
        self.pages = pages
        self.offsets: list[int] = []

    async def list_documents(self, session: Any, **kwargs: Any) -> list[Any]:
        self.offsets.append(kwargs["offset"])
        return self.pages.pop(0) if self.pages else []


@pytest.mark.asyncio
async def test_backfill_dispatches_every_page_until_one_is_empty(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    full_page = [SimpleNamespace(id=uuid4()) for _ in range(100)]
    repo = PagedRepository([full_page, [SimpleNamespace(id=uuid4())]])
    sent: list[dict[str, Any]] = []
    monkeypatch.setattr(document_tasks, "SessionLocal", session_factory(None))
    monkeypatch.setattr(document_tasks, "_document_repository", repo)
    monkeypatch.setattr(
        celery_app, "send_task", lambda name, kwargs: sent.append({"name": name, **kwargs})
    )
    org = uuid4()
    count = await backfill._backfill_dispatch_async(
        org, chunking_profile_config={"a": 1}, request_id="r", user_id="u"
    )
    assert count == 101 and len(sent) == 101
    assert repo.offsets == [0, 100]
    assert sent[0]["name"] == "documents.reindex"
    assert sent[0]["organization_id"] == str(org) and sent[0]["chunking_profile_config"] == {"a": 1}
    # An exactly-full last page is followed by one empty page.
    repo.pages = [full_page, []]
    repo.offsets.clear()
    assert (
        await backfill._backfill_dispatch_async(
            org, chunking_profile_config=None, request_id=None, user_id=None
        )
        == 100
    )
    assert repo.offsets == [0, 100]


def test_backfill_task_validates_organization_and_profile(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(PermanentTaskError, match="Invalid organization_id"):
        backfill.run_backfill_task(
            organization_id="nope", chunking_profile_config=None, request_id=None, user_id=None
        )

    def reject(config: Any) -> None:
        raise ValueError("bad profile")

    monkeypatch.setattr(document_tasks, "_make_chunking_service", reject)
    with pytest.raises(PermanentTaskError, match="Invalid chunking_profile_config: bad profile"):
        backfill.run_backfill_task(
            organization_id=str(uuid4()),
            chunking_profile_config={"x": 1},
            request_id=None,
            user_id=None,
        )


# ------------------------------------------------------------------------ chain


@pytest.mark.asyncio
async def test_resolve_run_id_ignores_malformed_document_ids() -> None:
    run_id, resumed = await chain.resolve_run_id(
        "not-a-uuid",
        claim_token="claim",
        resume_run_id="old-run",
        job_id=None,
        organization_id=None,
        chain=False,
    )
    assert (run_id, resumed) == ("claim", False)
    fresh, resumed_fresh = await chain.resolve_run_id(
        "not-a-uuid",
        claim_token="claim",
        resume_run_id="old-run",
        job_id=None,
        organization_id=None,
        chain=True,
    )
    assert resumed_fresh is False and fresh != "claim"


# --------------------------------------------------------------------- dispatch


def test_dispatch_stage_publishes_eagerly_in_tests(monkeypatch: pytest.MonkeyPatch) -> None:
    published: list[dict[str, Any]] = []
    task = SimpleNamespace(apply_async=lambda kwargs: published.append(kwargs) or "result")
    monkeypatch.setattr(dispatch, "stage_task", lambda stage: task)
    monkeypatch.setattr(dispatch, "celery_app_eager", lambda: True)
    assert dispatch.dispatch_stage("extract", {"k": 1}) == "result"  # type: ignore[arg-type]
    assert published == [{"k": 1}]

    def fail(kwargs: dict[str, Any]) -> Any:
        raise ConnectionError("broker down")

    monkeypatch.setattr(dispatch, "celery_app_eager", lambda: False)
    monkeypatch.setattr(
        dispatch,
        "stage_task",
        lambda stage: SimpleNamespace(apply_async=fail, name="stage.extract"),
    )
    with pytest.raises(TransientTaskError):
        dispatch.dispatch_stage("extract", {"k": 1})  # type: ignore[arg-type]


# -------------------------------------------------------------------- documents


@pytest.mark.asyncio
async def test_load_document_raises_when_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    class Repo:
        async def get_document_by_id(self, session: Any, **kwargs: Any) -> None:
            return None

    ctx = SimpleNamespace(
        deps=SimpleNamespace(SessionLocal=session_factory(None), document_repository=Repo()),
        document_id=uuid4(),
        document_id_str="doc-1",
    )
    with pytest.raises(Exception) as raised:
        await documents_module.load_document(ctx)  # type: ignore[arg-type]
    assert "doc-1" in str(raised.value) or "not found" in str(raised.value).lower()


# ---------------------------------------------------------------------- reindex


@pytest.mark.asyncio
async def test_graph_reindex_rejects_bad_and_missing_documents(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with pytest.raises(PermanentTaskError, match="Invalid document_id: nope"):
        await reindex._reindex_document_graph_async("nope")

    class Repo:
        async def get_document_by_id(self, session: Any, **kwargs: Any) -> None:
            return None

    monkeypatch.setattr(document_tasks, "SessionLocal", session_factory(None))
    monkeypatch.setattr(document_tasks, "_document_repository", Repo())
    missing = str(uuid4())
    with pytest.raises(PermanentTaskError, match=f"Document not found: {missing}"):
        await reindex._reindex_document_graph_async(missing)


# -------------------------------------------------------------------- task_base


def test_resolve_missing_tenant(monkeypatch: pytest.MonkeyPatch) -> None:
    assert task_base._resolve_missing_tenant("not-a-uuid") is None
    doc_id = str(uuid4())
    monkeypatch.setattr(document_tasks, "_run", lambda coro: (coro.close(), "org-1")[1])
    assert task_base._resolve_missing_tenant(doc_id) == "org-1"
    monkeypatch.setattr(document_tasks, "_run", lambda coro: (coro.close(), None)[1])
    assert task_base._resolve_missing_tenant(doc_id) is None

    def explode(coro: Any) -> Any:
        coro.close()
        raise RuntimeError("no maintenance role")

    monkeypatch.setattr(document_tasks, "_run", explode)
    assert task_base._resolve_missing_tenant(doc_id) is None


# ----------------------------------------------------------------------- tenant


async def seed_document(db: AsyncSession) -> tuple[Organization, Document]:
    org = Organization(name="T", slug=f"t-{uuid4().hex}")
    db.add(org)
    await db.flush()
    user = User(
        organization_id=org.id, external_auth_id=f"u-{uuid4().hex}", email=f"{uuid4().hex}@e.com"
    )
    db.add(user)
    await db.flush()
    doc = Document(
        organization_id=org.id,
        uploaded_by_user_id=user.id,
        filename="t.pdf",
        file_type="pdf",
        storage_bucket="b",
        storage_object_key=f"k/{uuid4()}",
        status="indexed",
        checksum=uuid4().hex * 2,
    )
    db.add(doc)
    await db.flush()
    return org, doc


@pytest.mark.asyncio
async def test_check_document_tenant(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    org, doc = await seed_document(db_session)
    monkeypatch.setattr(document_tasks, "SessionLocal", session_factory(db_session))
    await tenant.check_document_tenant(doc.id, org.id)
    await tenant.check_document_tenant("nope", org.id)
    await tenant.check_document_tenant(doc.id, None)
    with pytest.raises(TenantMismatchError):
        await tenant.check_document_tenant(doc.id, uuid4())


@pytest.mark.asyncio
async def test_maintenance_lookup_resolves_or_degrades(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.db import session as db_module

    org, doc = await seed_document(db_session)
    monkeypatch.setattr(db_module, "maintenance_session", session_factory(db_session))
    assert await tenant.resolve_document_organization(doc.id) == str(org.id)
    assert await tenant.resolve_document_organization(uuid4()) is None
    assert await tenant.resolve_document_organization("nope") is None
    assert await tenant.resolve_document_organization(None) is None

    @asynccontextmanager
    async def broken() -> Any:
        raise RuntimeError("role missing")
        yield

    monkeypatch.setattr(db_module, "maintenance_session", broken)
    assert await tenant._owner_via_maintenance(doc.id) is None


@pytest.mark.asyncio
async def test_owner_found_only_through_maintenance_is_a_mismatch(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.db import session as db_module

    org, doc = await seed_document(db_session)

    async def invisible(factory: Any, document_id: UUID) -> None:
        return None

    monkeypatch.setattr(tenant, "_owner_via", invisible)
    monkeypatch.setattr(db_module, "maintenance_session", session_factory(db_session))
    with pytest.raises(TenantMismatchError):
        await tenant.check_document_tenant(doc.id, uuid4())
    await tenant.check_document_tenant(doc.id, org.id)


def test_ensure_document_tenant_skips_unparseable_ids(monkeypatch: pytest.MonkeyPatch) -> None:
    ran: list[Any] = []
    monkeypatch.setattr(document_tasks, "_run", lambda coro: (coro.close(), ran.append(1))[1])
    tenant.ensure_document_tenant("nope", str(uuid4()))
    tenant.ensure_document_tenant(str(uuid4()), None)
    assert ran == []
    tenant.ensure_document_tenant(str(uuid4()), str(uuid4()))
    assert ran == [1]
