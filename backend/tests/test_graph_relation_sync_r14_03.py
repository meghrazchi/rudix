"""Relation sync workflow, ingestion stage, sync task and failure paths (R14-03)."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any
from uuid import UUID, uuid4

import pytest
from graph_relation_fakes import FakeGraph
from graph_vector_fakes import quiet_similarity
from ingestion_chain_support import (
    ALL_STAGES,
    ChainHarness,
    chain,  # noqa: F401  (fixture)
    state,
)
from ingestion_golden_support import ingestion_env  # noqa: F401  (fixture)
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

import app.clients.neo4j_client as neo4j_module
from app.application.graph import relation_sync
from app.application.graph.relation_sync import (
    RelationSyncOutcome,
    record_relations_status,
    run_relation_sync,
)
from app.core.config import settings
from app.domains.graph.schemas.document_relations import RelationSyncStatus
from app.models.collection import Collection, CollectionDocument
from app.models.document import Document
from app.models.enums import GraphRelationsStatus
from app.models.organization import Organization
from app.models.user import User
from app.workers import graph_relation_tasks
from app.workers.ingestion import tasks as ingest_tasks
from app.workers.ingestion.stages.base import POST_FINALIZE, StageName

PROFILE_CONFIG = {"strategy": "token_recursive", "chunk_size_tokens": 25, "chunk_overlap_tokens": 5}


def _scope(session: AsyncSession) -> Any:
    @asynccontextmanager
    async def factory() -> AsyncIterator[AsyncSession]:
        yield session

    return factory


@pytest.fixture
def graph(monkeypatch: pytest.MonkeyPatch) -> FakeGraph:
    fake = FakeGraph()
    monkeypatch.setattr(settings, "enterprise_graph_enabled", True)
    monkeypatch.setattr(settings, "document_relations_enabled", False)
    monkeypatch.setattr(settings, "neo4j_database", "neo4j")
    monkeypatch.setattr(neo4j_module, "_neo4j_driver", fake)
    quiet_similarity(monkeypatch)
    return fake


@dataclass(frozen=True)
class Seed:
    org: UUID
    doc: UUID
    collection: UUID


async def _seed(session: AsyncSession) -> Seed:
    suffix = uuid4().hex[:10]
    org = Organization(name=f"Sync {suffix}", slug=f"sync-{suffix}")
    session.add(org)
    await session.flush()
    user = User(organization_id=org.id, external_auth_id=suffix, email=f"{suffix}@x.test")
    session.add(user)
    await session.flush()
    document = Document(
        organization_id=org.id,
        uploaded_by_user_id=user.id,
        filename="a.txt",
        file_type="txt",
        storage_bucket="documents",
        storage_object_key=f"uploads/{uuid4()}.txt",
        status="indexed",
    )
    collection = Collection(organization_id=org.id, name="Policies")
    session.add_all([document, collection])
    await session.flush()
    session.add(CollectionDocument(collection_id=collection.id, document_id=document.id))
    seed = Seed(org.id, document.id, collection.id)
    await session.commit()
    return seed


async def _status(session: AsyncSession, document_id: UUID) -> str | None:
    session.expire_all()
    return (
        await session.execute(
            select(Document.graph_relations_status).where(Document.id == document_id)
        )
    ).scalar_one()


async def test_sync_writes_relations_and_records_completed(
    db_session: AsyncSession, graph: FakeGraph
) -> None:
    seed = await _seed(db_session)
    outcome = await run_relation_sync(
        _scope(db_session), organization_id=seed.org, document_id=seed.doc
    )
    assert outcome.status is GraphRelationsStatus.completed
    assert outcome.counts == {
        "created": 1,
        "updated": 0,
        "deleted": 0,
        "unchanged": 0,
        "failed_batches": 0,
    }
    assert len(graph.relations(str(seed.org))) == 1
    assert await _status(db_session, seed.doc) == "completed"
    # A second run changes nothing: every relation is already in the graph.
    again = await run_relation_sync(
        _scope(db_session), organization_id=seed.org, document_id=seed.doc
    )
    assert again.counts["created"] == 0 and again.counts["unchanged"] == 1
    # Dropping the membership removes the edge.
    await db_session.delete(await db_session.get(CollectionDocument, (seed.collection, seed.doc)))
    await db_session.commit()
    removed = await run_relation_sync(
        _scope(db_session), organization_id=seed.org, document_id=seed.doc
    )
    assert removed.counts["deleted"] == 1 and not graph.relations(str(seed.org))


async def test_sync_reports_partial_and_unavailable_graph(
    db_session: AsyncSession, graph: FakeGraph, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed = await _seed(db_session)
    graph.fail_writes = {0, 1, 2, 3}
    partial = await run_relation_sync(
        _scope(db_session), organization_id=seed.org, document_id=seed.doc
    )
    assert partial.status is GraphRelationsStatus.partial
    assert partial.counts["failed_batches"] >= 1
    assert await _status(db_session, seed.doc) == "partial"
    monkeypatch.setattr(neo4j_module, "_neo4j_driver", None)
    down = await run_relation_sync(
        _scope(db_session), organization_id=seed.org, document_id=seed.doc
    )
    assert down.status is GraphRelationsStatus.failed
    assert await _status(db_session, seed.doc) == "failed"


async def test_sync_is_skipped_when_relations_are_off(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "document_relations_enabled", False)
    seed = await _seed(db_session)
    assert settings.enterprise_graph_enabled is False
    outcome = await run_relation_sync(
        _scope(db_session), organization_id=seed.org, document_id=seed.doc
    )
    assert outcome == RelationSyncOutcome(GraphRelationsStatus.skipped)
    assert outcome.as_metrics() == {"graph_relations_status": "skipped"}
    assert await _status(db_session, seed.doc) == "skipped"


async def test_unexpected_error_is_recorded_without_leaking_details(
    db_session: AsyncSession, graph: FakeGraph, caplog: pytest.LogCaptureFixture
) -> None:
    seed = await _seed(db_session)

    class Boom:
        async def sync_document(self, *args: Any) -> Any:
            raise RuntimeError("secret document text: Quarterly numbers")

    outcome = await run_relation_sync(
        _scope(db_session),
        organization_id=seed.org,
        document_id=seed.doc,
        service=Boom(),  # type: ignore[arg-type]
    )
    assert outcome.status is GraphRelationsStatus.failed
    assert outcome.as_metrics() == {
        "graph_relations_status": "failed",
        "error_type": "RuntimeError",
    }
    assert "Quarterly" not in caplog.text
    assert await _status(db_session, seed.doc) == "failed"


async def test_status_is_scoped_to_the_organization_and_never_raises(
    db_session: AsyncSession, caplog: pytest.LogCaptureFixture
) -> None:
    seed = await _seed(db_session)
    await record_relations_status(
        _scope(db_session),
        organization_id=uuid4(),  # another organization: matches no row
        document_id=seed.doc,
        status=GraphRelationsStatus.completed,
    )
    assert await _status(db_session, seed.doc) is None

    @asynccontextmanager
    async def broken() -> AsyncIterator[AsyncSession]:
        raise ConnectionError("db down at postgres://user:pw@host")
        yield  # pragma: no cover

    await record_relations_status(
        broken, organization_id=seed.org, document_id=seed.doc, status=GraphRelationsStatus.failed
    )
    assert "pw@host" not in caplog.text


def test_sync_status_mapping_covers_every_sync_status() -> None:
    assert set(relation_sync._STATUS_BY_SYNC) == set(RelationSyncStatus)


# --- ingestion chain ------------------------------------------------------------------


def test_chain_records_relation_status(chain: ChainHarness, graph: FakeGraph) -> None:  # noqa: F811
    env = chain.env
    seeded = env.seed()
    chain.process(seeded, chunking_profile_config=PROFILE_CONFIG)
    final = env.run_async(state(env, seeded))
    assert final["completed"] == ALL_STAGES
    metrics = final["stage_metrics"][StageName.graph_relations]
    assert metrics["graph_relations_status"] == "completed"
    assert chain.stages()[-1] == "graph_relations"

    async def _document_status() -> str | None:
        async with env.factory() as session:
            return (
                await session.execute(
                    select(Document.graph_relations_status).where(Document.id == seeded.document_id)
                )
            ).scalar_one()

    assert env.run_async(_document_status()) == "completed"


def test_chain_skips_relations_when_they_are_off(chain: ChainHarness) -> None:  # noqa: F811
    env = chain.env
    env.monkeypatch.setattr(settings, "document_relations_enabled", False)
    seeded = env.seed()
    chain.process(seeded, chunking_profile_config=PROFILE_CONFIG)
    final = env.run_async(state(env, seeded))
    assert final["stage_metrics"][StageName.graph_relations] == {
        "graph_relations_status": "skipped"
    }
    assert final["failed_jobs"] == []


def test_post_finalize_stages_never_fail_the_document() -> None:
    assert POST_FINALIZE == {StageName.graph_extract, StageName.graph_relations}


# --- stage task failure handling --------------------------------------------------------


def test_relations_task_failure_hook(ingestion_env: Any) -> None:  # noqa: F811
    task = ingest_tasks.graph_relations_task
    name, queue, metadata = task.failed_job_identity({"run_id": "r1", "mode": "reindex"}, None)
    assert (name, queue, metadata) == (
        "documents.graph_relations_sync",
        settings.celery_queue_documents_graph,
        {"stage": "graph_relations", "run_id": "r1"},
    )
    env = ingestion_env
    seeded = env.seed()
    task.on_terminal_failure(
        exc=RuntimeError("x"),
        args=(),
        kwargs={
            "document_id": str(seeded.document_id),
            "organization_id": str(seeded.organization_id),
        },
    )

    async def _read() -> str | None:
        async with env.factory() as session:
            return (
                await session.execute(
                    select(Document.graph_relations_status).where(Document.id == seeded.document_id)
                )
            ).scalar_one()

    assert env.run_async(_read()) == "failed"
    # A malformed message is ignored instead of raising out of the failure hook.
    task.on_terminal_failure(
        exc=RuntimeError("x"), args=(), kwargs={"document_id": "nope", "organization_id": "nope"}
    )


# --- standalone sync task ---------------------------------------------------------------


def test_sync_task_runs_the_workflow(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[UUID, UUID]] = []

    async def fake(factory: Any, *, organization_id: UUID, document_id: UUID) -> Any:
        calls.append((organization_id, document_id))
        return RelationSyncOutcome(GraphRelationsStatus.completed)

    monkeypatch.setattr(graph_relation_tasks, "run_relation_sync", fake)
    org, doc = uuid4(), uuid4()
    result = graph_relation_tasks.sync_document_relations_task.run(
        organization_id=str(org), document_id=str(doc)
    )
    assert result == {"status": "completed"}
    assert calls == [(org, doc)]
    assert graph_relation_tasks.SYNC_TASK_NAME == "documents.graph_relations_sync"


def test_sync_task_accepts_the_failed_job_retry_kwargs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.interfaces.http import failed_jobs
    from app.models.failed_job import FailedJob

    calls: list[tuple[UUID, UUID]] = []

    async def fake(factory: Any, *, organization_id: UUID, document_id: UUID) -> Any:
        calls.append((organization_id, document_id))
        return RelationSyncOutcome(GraphRelationsStatus.completed)

    monkeypatch.setattr(graph_relation_tasks, "run_relation_sync", fake)
    sent: list[dict[str, Any]] = []
    monkeypatch.setattr(
        failed_jobs.celery_app,
        "send_task",
        lambda name, kwargs, queue: sent.append({"name": name, "kwargs": kwargs}),
    )
    org, doc = uuid4(), uuid4()
    job = FailedJob(
        id=uuid4(),
        organization_id=org,
        task_name=graph_relation_tasks.SYNC_TASK_NAME,
        entity_type="document",
        entity_id=doc,
        queue_name="default",
    )
    failed_jobs._dispatch_retry(job)
    assert sent[0]["name"] == "documents.graph_relations_sync"
    result = graph_relation_tasks.sync_document_relations_task.run(**sent[0]["kwargs"])
    assert result == {"status": "completed"}
    assert calls == [(org, doc)]


def test_terminal_graph_extract_failure_still_dispatches_relations(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    task = ingest_tasks.STAGE_TASKS[StageName.graph_extract]
    dispatched: list[tuple[Any, dict[str, Any]]] = []
    marked: list[Any] = []

    class _Deps:
        def run(self, coro: Any) -> None:
            coro.close()

        def update_document_graph_status_async(self, document_id: Any, **kw: Any) -> Any:
            marked.append(kw["status"])

            async def _noop() -> None:
                return None

            return _noop()

    monkeypatch.setattr(ingest_tasks, "current_deps", lambda: _Deps())
    monkeypatch.setattr(
        ingest_tasks, "dispatch_stage", lambda stage, kw: dispatched.append((stage, kw))
    )
    kwargs = {"document_id": str(uuid4()), "organization_id": str(uuid4()), "run_id": "r1"}
    task.on_terminal_failure(exc=RuntimeError("x"), args=(), kwargs=kwargs)
    assert marked == ["failed"]
    assert dispatched == [(StageName.graph_relations, kwargs)]

    # A failing status write or publish never raises out of the failure hook.
    def _boom(*_: Any, **__: Any) -> None:
        raise RuntimeError("down")

    _Deps.run = lambda self, coro: (coro.close(), _boom())  # type: ignore[assignment,method-assign]
    monkeypatch.setattr(ingest_tasks, "dispatch_stage", _boom)
    task.on_terminal_failure(exc=RuntimeError("x"), args=(), kwargs=kwargs)
    task.on_terminal_failure(exc=RuntimeError("x"), args=(), kwargs={"document_id": "nope"})
