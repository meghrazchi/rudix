"""Relation graph metrics and backfill progress (R14-10)."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any
from uuid import UUID, uuid4

import pytest
from graph_relation_fakes import FakeGraph
from graph_relation_query_fakes import QueryFakeGraph
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession
from test_admin_graph_relation_ops_r14_08 import BACKFILL, STATUS, _docs
from test_graph_relation_service_r14_02 import Builder, _rel, _seed

import app.clients.neo4j_client as neo4j_module
from app.application.graph import relation_backfill
from app.application.graph import relation_backfill_progress as progress
from app.application.graph.relation_sync import run_relation_sync
from app.clients import redis_client as redis_module
from app.core import metrics_workers as mw
from app.core.config import settings
from app.core.metrics import registry
from app.domains.graph.repositories import document_relation_queries as q
from app.domains.graph.repositories.document_relation_queries import (
    DocumentRelationQueries,
    GraphReadFailed,
)
from app.domains.graph.schemas.document_relations import DocumentRelationType as T
from app.domains.graph.services.graph_relation_service import GraphRelationService
from app.models.enums import OrganizationRole
from tests.cov_http3_support import seed_org, seed_user

pytest_plugins = ["tests.cov_http3_support"]

ORG = UUID("11111111-1111-1111-1111-111111111111")
OTHER = UUID("22222222-2222-2222-2222-222222222222")


def _sample(name: str, **labels: str) -> float:
    return registry.get_sample_value(name, labels) or 0.0


@pytest.fixture
def metrics_on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "metrics_enabled", True)


class FakeRedis:
    def __init__(self) -> None:
        self.values: dict[str, str] = {}
        self.ttl: dict[str, int] = {}
        self.fail = False

    async def set(self, key: str, value: str, ex: int | None = None) -> None:
        if self.fail:
            raise ConnectionError("redis down")
        self.values[key] = value
        self.ttl[key] = int(ex or 0)

    async def get(self, key: str) -> str | None:
        if self.fail:
            raise ConnectionError("redis down")
        return self.values.get(key)


@pytest.fixture
def redis(monkeypatch: pytest.MonkeyPatch) -> FakeRedis:
    fake = FakeRedis()
    monkeypatch.setattr(redis_module, "redis_client", fake)
    return fake


# ----------------------------------------------------------------------------- metrics


def test_record_functions_update_series(metrics_on: None) -> None:
    before = _sample("rudix_graph_relations_total", type="REFERENCES", change="created")
    mw.record_graph_relations_written("REFERENCES", created=2, updated=0)
    mw.record_graph_relations_written("REFERENCES", created=0, updated=3)
    assert _sample("rudix_graph_relations_total", type="REFERENCES", change="created") == (
        before + 2
    )
    mw.record_graph_relations_deleted("REFERENCES", 4)
    mw.record_graph_relations_deleted("REFERENCES", 0)
    assert _sample("rudix_graph_relations_deleted_total", type="REFERENCES") >= 4
    mw.record_graph_relation_sync("completed", 0.2)
    assert _sample("rudix_graph_relation_syncs_total", outcome="completed") >= 1
    assert _sample("rudix_graph_relation_sync_seconds_count", outcome="completed") >= 1
    mw.record_graph_query("related_documents", "ok", -1.0)
    assert _sample("rudix_graph_query_seconds_count", query="related_documents", outcome="ok") >= 1


def test_record_functions_are_silent_when_metrics_are_off_or_broken(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "metrics_enabled", False)
    base = _sample("rudix_graph_relation_syncs_total", outcome="off")
    mw.record_graph_relation_sync("off", 1.0)
    mw.record_graph_relations_written("REFERENCES", created=1, updated=1)
    mw.record_graph_relations_deleted("REFERENCES", 1)
    assert _sample("rudix_graph_relation_syncs_total", outcome="off") == base
    monkeypatch.setattr(settings, "metrics_enabled", True)
    # Labels the series does not have make prometheus raise; the recorders swallow it.
    monkeypatch.setattr(mw, "GRAPH_RELATIONS_TOTAL", object())
    monkeypatch.setattr(mw, "GRAPH_RELATIONS_DELETED_TOTAL", object())
    monkeypatch.setattr(mw, "GRAPH_QUERY_SECONDS", object())
    mw.record_graph_relations_written("REFERENCES", created=1, updated=0)
    mw.record_graph_relations_deleted("REFERENCES", 1)
    mw.record_graph_query("related_documents", "ok", 0.1)


async def test_service_records_written_and_deleted_relations_per_type(
    db_session: AsyncSession, metrics_on: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = FakeGraph()
    monkeypatch.setattr(settings, "enterprise_graph_enabled", True)
    monkeypatch.setattr(settings, "document_relations_enabled", False)
    monkeypatch.setattr(settings, "neo4j_database", "neo4j")
    monkeypatch.setattr(neo4j_module, "_neo4j_driver", fake)
    org, (d1, d2, _d3) = await _seed(db_session)
    builder = Builder((T.SUPERSEDES,), rows={str(d1): [_rel(org, T.SUPERSEDES, d2, d1)]})
    created = _sample("rudix_graph_relations_total", type="SUPERSEDES", change="created")
    deleted = _sample("rudix_graph_relations_deleted_total", type="SUPERSEDES")
    service = GraphRelationService([builder])
    await service.sync_document(db_session, org, d1)
    assert _sample("rudix_graph_relations_total", type="SUPERSEDES", change="created") == (
        created + 1
    )
    builder.rows = {}
    await service.sync_document(db_session, org, d1)
    assert _sample("rudix_graph_relations_deleted_total", type="SUPERSEDES") == deleted + 1


async def test_sync_records_duration_and_outcome_not_when_skipped(
    db_session: AsyncSession, metrics_on: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    @asynccontextmanager
    async def factory() -> AsyncIterator[AsyncSession]:
        yield db_session

    org, (d1, _d2, _d3) = await _seed(db_session)
    count = "rudix_graph_relation_syncs_total"
    monkeypatch.setattr(settings, "enterprise_graph_enabled", False)
    skipped = _sample(count, outcome="skipped")
    await run_relation_sync(factory, organization_id=org, document_id=d1)
    assert _sample(count, outcome="skipped") == skipped
    monkeypatch.setattr(settings, "enterprise_graph_enabled", True)
    monkeypatch.setattr(settings, "document_relations_enabled", False)

    class Boom(GraphRelationService):
        async def sync_document(self, *args: Any, **kwargs: Any) -> Any:
            raise RuntimeError("boom")

    failed = _sample(count, outcome="failed")
    outcome = await run_relation_sync(
        factory, organization_id=org, document_id=d1, service=Boom([])
    )
    assert outcome.status.value == "failed"
    assert _sample(count, outcome="failed") == failed + 1


async def test_relation_reads_record_latency_with_outcome(
    metrics_on: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = QueryFakeGraph()
    monkeypatch.setattr(settings, "enterprise_graph_enabled", True)
    monkeypatch.setattr(settings, "document_relations_enabled", False)
    monkeypatch.setattr(settings, "neo4j_database", "neo4j")
    monkeypatch.setattr(neo4j_module, "_neo4j_driver", fake)
    labels = {"query": "related_documents"}
    ok = _sample("rudix_graph_query_seconds_count", outcome="ok", **labels)
    await DocumentRelationQueries().related_documents(organization_id=str(ORG), document_id="a")
    assert _sample("rudix_graph_query_seconds_count", outcome="ok", **labels) == ok + 1

    async def broken(awaitable: Any, **kwargs: Any) -> Any:
        awaitable.close()
        raise TimeoutError

    monkeypatch.setattr(q.asyncio, "wait_for", broken)
    failed = _sample("rudix_graph_query_seconds_count", outcome="failed", **labels)
    with pytest.raises(GraphReadFailed):
        await DocumentRelationQueries().related_documents(organization_id=str(ORG), document_id="a")
    assert _sample("rudix_graph_query_seconds_count", outcome="failed", **labels) == failed + 1


# ----------------------------------------------------------------------------- progress


async def test_progress_tracks_a_job_through_its_batches(redis: FakeRedis) -> None:
    job = uuid4()
    await progress.record_backfill_started(ORG, job, documents_total=5)
    started = await progress.read_backfill_progress(ORG)
    assert started is not None and started.status == "running"
    assert (started.documents_total, started.documents_processed, started.batches) == (5, 0, 0)
    key = progress._key(ORG)
    assert redis.ttl[key] == settings.graph_backfill_progress_ttl_seconds
    await progress.record_backfill_batch(ORG, job, documents=3, finished=False)
    await progress.record_backfill_batch(ORG, job, documents=2, finished=True)
    done = await progress.read_backfill_progress(ORG)
    assert done is not None and done.status == "completed"
    assert (done.documents_processed, done.batches) == (5, 2)
    assert done.finished_at is not None and done.job_id == str(job)
    assert json.loads(redis.values[key])["job_id"] == str(job)


async def test_progress_is_per_organization_and_ignores_older_jobs(redis: FakeRedis) -> None:
    old, new = uuid4(), uuid4()
    await progress.record_backfill_started(ORG, old, documents_total=1)
    await progress.record_backfill_started(ORG, new, documents_total=9)
    await progress.record_backfill_batch(ORG, old, documents=1, finished=True)
    latest = await progress.read_backfill_progress(ORG)
    assert latest is not None and latest.job_id == str(new)
    assert (latest.status, latest.documents_processed) == ("running", 0)
    assert await progress.read_backfill_progress(OTHER) is None
    # A batch for a job whose progress expired (or never existed) writes nothing.
    await progress.record_backfill_batch(OTHER, old, documents=1, finished=True)
    assert await progress.read_backfill_progress(OTHER) is None


async def test_progress_never_fails_the_caller(
    redis: FakeRedis, monkeypatch: pytest.MonkeyPatch
) -> None:
    job = uuid4()
    await progress.record_backfill_started(ORG, job, documents_total=1)
    redis.fail = True
    await progress.record_backfill_started(ORG, job, documents_total=1)
    await progress.record_backfill_batch(ORG, job, documents=1, finished=False)
    assert await progress.read_backfill_progress(ORG) is None
    redis.fail = False
    redis.values[progress._key(ORG)] = "not json"
    assert await progress.read_backfill_progress(ORG) is None
    redis.values[progress._key(ORG)] = json.dumps([1, 2])
    assert await progress.read_backfill_progress(ORG) is None
    redis.values[progress._key(ORG)] = json.dumps({"job_id": "x"})
    assert await progress.read_backfill_progress(ORG) is None
    monkeypatch.setattr(redis_module, "redis_client", None)
    await progress.record_backfill_started(ORG, job, documents_total=1)
    assert await progress.read_backfill_progress(ORG) is None


async def test_progress_advances_in_a_worker_without_the_module_client(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.application.realtime import publisher

    fake = FakeRedis()
    monkeypatch.setattr(redis_module, "redis_client", None)
    monkeypatch.setattr(publisher, "_worker_mode", True)
    monkeypatch.setattr(publisher, "_worker_client", None)
    monkeypatch.setattr("app.clients.factory.create_redis_client", lambda *_a, **_k: fake)
    job = uuid4()
    await progress.record_backfill_started(ORG, job, documents_total=2)
    await progress.record_backfill_batch(ORG, job, documents=2, finished=True)
    done = await progress.read_backfill_progress(ORG)
    assert done is not None and done.status == "completed" and done.documents_processed == 2


async def test_progress_start_does_not_lower_and_total_clamps(redis: FakeRedis) -> None:
    job = uuid4()
    await progress.record_backfill_started(ORG, job, documents_total=2)
    await progress.record_backfill_batch(ORG, job, documents=2, finished=False)
    await progress.record_backfill_started(ORG, job, documents_total=2)  # late announce
    await progress.record_backfill_batch(ORG, job, documents=2, finished=True)  # redelivery
    value = await progress.read_backfill_progress(ORG)
    assert value is not None and value.documents_processed == 2 and value.batches == 2


async def test_backfill_start_still_accepted_when_announce_fails(
    cov_client: AsyncClient,
    db_session: AsyncSession,
    graph_on: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def no_publish(session: AsyncSession) -> list[Any]:
        return []

    async def boom(*_a: object, **_k: object) -> None:
        raise RuntimeError("db down")

    monkeypatch.setattr(
        "app.interfaces.http.admin_graph_relation_ops.outbox.publish_after_commit", no_publish
    )
    monkeypatch.setattr("app.interfaces.http.admin_graph_relation_ops.announce_backfill", boom)
    org = await seed_org(db_session)
    _user, headers = await seed_user(db_session, org, OrganizationRole.admin)
    assert (await cov_client.post(BACKFILL, headers=headers)).status_code == 202


# ----------------------------------------------------------------------------- endpoints


@pytest.fixture(autouse=False)
def graph_on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "enterprise_graph_enabled", True)
    monkeypatch.setattr(settings, "document_relations_enabled", False)


async def test_backfill_job_reports_progress_in_the_status_endpoint(
    cov_client: AsyncClient,
    db_session: AsyncSession,
    redis: FakeRedis,
    graph_on: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def no_publish(session: AsyncSession) -> list[Any]:
        return []

    monkeypatch.setattr(
        "app.interfaces.http.admin_graph_relation_ops.outbox.publish_after_commit", no_publish
    )
    monkeypatch.setattr(settings, "graph_backfill_batch_size", 2)
    monkeypatch.setattr(neo4j_module, "_neo4j_driver", None)
    org = await seed_org(db_session)
    user, headers = await seed_user(db_session, org, OrganizationRole.admin)
    await _docs(db_session, org, user, 3)
    other = await seed_org(db_session, "Other")
    other_user, other_headers = await seed_user(db_session, other, OrganizationRole.admin)
    await _docs(db_session, other, other_user, 7)

    assert (await cov_client.get(STATUS, headers=headers)).json()["backfill"] is None
    job = UUID((await cov_client.post(BACKFILL, headers=headers)).json()["job_id"])
    running = (await cov_client.get(STATUS, headers=headers)).json()["backfill"]
    assert running["status"] == "running" and running["job_id"] == str(job)
    assert (running["documents_total"], running["documents_processed"]) == (3, 0)

    class _Factory:
        def __call__(self) -> _Factory:
            return self

        async def __aenter__(self) -> AsyncSession:
            return db_session

        async def __aexit__(self, *_: object) -> None:
            return None

    async def run(after_id: UUID | None) -> relation_backfill.BackfillBatch:
        return await relation_backfill.run_backfill_task(
            _Factory(), organization_id=org.id, job_id=job, after_id=after_id
        )

    first = await run(None)
    assert first.next_cursor is not None
    mid = (await cov_client.get(STATUS, headers=headers)).json()["backfill"]
    assert (mid["documents_processed"], mid["batches"], mid["status"]) == (2, 1, "running")
    last = await run(first.next_cursor)
    assert last.next_cursor is None
    done = (await cov_client.get(STATUS, headers=headers)).json()["backfill"]
    assert (done["documents_processed"], done["status"]) == (3, "completed")
    assert done["finished_at"] is not None
    # Another organization sees none of it, and no document ids or names are in the value.
    assert (await cov_client.get(STATUS, headers=other_headers)).json()["backfill"] is None
    assert set(done) == {
        "job_id",
        "status",
        "documents_total",
        "documents_processed",
        "batches",
        "started_at",
        "updated_at",
        "finished_at",
    }


async def test_progress_is_not_recorded_when_the_batch_does_not_commit(
    redis: FakeRedis, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "enterprise_graph_enabled", True)
    monkeypatch.setattr(settings, "document_relations_enabled", False)
    job = uuid4()
    await progress.record_backfill_started(ORG, job, documents_total=3)

    class _Failing:
        def __call__(self) -> _Failing:
            return self

        async def __aenter__(self) -> AsyncSession:
            return db_session

        async def __aexit__(self, *_: object) -> None:
            return None

    async def boom() -> None:
        raise ConnectionError("commit failed")

    monkeypatch.setattr(db_session, "commit", boom)
    with pytest.raises(ConnectionError):
        await relation_backfill.run_backfill_task(
            _Failing(), organization_id=ORG, job_id=job, after_id=None
        )
    current = await progress.read_backfill_progress(ORG)
    assert current is not None
    assert (current.documents_processed, current.batches) == (0, 0)
