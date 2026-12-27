# ruff: noqa: I001
"""Admin relation status and backfill (R14-08)."""

from tests.cov_http3_support import seed_org, seed_user

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
from graph_relation_query_fakes import QueryFakeGraph
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

import app.clients.neo4j_client as neo4j_module
from app.application.graph import relation_backfill
from app.core.config import settings
from app.domains.graph.repositories import document_relation_stats as stats
from app.domains.graph.repositories.document_relation_queries import GraphReadFailed
from app.models.usage import AuditLog
from app.models.document import Document
from app.models.enums import OrganizationRole
from app.models.organization import Organization
from app.models.outbox import OutboxMessage
from app.models.user import User
from app.workers import graph_relation_tasks

pytest_plugins = ["tests.cov_http3_support"]

STATUS = "/api/v1/admin/graph/relations/status"
BACKFILL = "/api/v1/admin/graph/relations/backfill"


@pytest.fixture(autouse=True)
def graph_on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "enterprise_graph_enabled", True)
    # These tests cover the reads from Neo4j; test_stored_relations_* cover PostgreSQL.
    monkeypatch.setattr(settings, "document_relations_enabled", False)


async def _docs(
    session: AsyncSession,
    org: Organization,
    user: User,
    count: int,
    *,
    status: str = "indexed",
    sync_status: str | None = None,
) -> list[Document]:
    docs = [
        Document(
            organization_id=org.id,
            uploaded_by_user_id=user.id,
            filename=f"d{i}.pdf",
            file_type="pdf",
            storage_bucket="documents",
            storage_object_key=f"uploads/{uuid4()}.pdf",
            status=status,
            graph_relations_status=sync_status,
        )
        for i in range(count)
    ]
    session.add_all(docs)
    await session.commit()
    return docs


async def test_status_counts_documents_and_relations(
    cov_client: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    org = await seed_org(db_session)
    user, headers = await seed_user(db_session, org, OrganizationRole.admin)
    await _docs(db_session, org, user, 2, sync_status="completed")
    await _docs(db_session, org, user, 1, sync_status="failed")
    await _docs(db_session, org, user, 1, sync_status="partial")
    await _docs(db_session, org, user, 1, sync_status="skipped")
    await _docs(db_session, org, user, 3)
    await _docs(db_session, org, user, 4, status="deleted", sync_status="failed")
    other = await seed_org(db_session, "Other")
    other_user, other_headers = await seed_user(db_session, other, OrganizationRole.admin)
    await _docs(db_session, other, other_user, 5, sync_status="failed")
    monkeypatch.setattr(neo4j_module, "_neo4j_driver", QueryFakeGraph())
    seen: list[str] = []

    async def fake_counts(organization_id: UUID | str) -> stats.RelationCounts:
        seen.append(str(organization_id))
        return stats.RelationCounts({"SIMILAR_TO": 4, "REFERENCES": 1}, "2026-12-03T10:00:00+00:00")

    monkeypatch.setattr("app.application.graph.relation_status.relation_counts", fake_counts)
    body = (await cov_client.get(STATUS, headers=headers)).json()
    assert body["graph_status"] == "ok"
    assert body["relations_by_type"] == {"SIMILAR_TO": 4, "REFERENCES": 1}
    assert (body["relations_total"], body["failures"]) == (5, 2)
    assert body["last_relation_change_at"] == "2026-12-03T10:00:00+00:00"
    assert body["documents"] == {
        "completed": 2,
        "partial": 1,
        "failed": 1,
        "skipped": 1,
        "not_synced": 3,
    }
    assert seen == [str(org.id)]
    theirs = (await cov_client.get(STATUS, headers=other_headers)).json()
    assert theirs["documents"]["failed"] == 5 and theirs["documents"]["completed"] == 0


async def test_status_reports_unavailable_when_there_is_no_graph_driver(
    cov_client: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    org = await seed_org(db_session)
    _, headers = await seed_user(db_session, org, OrganizationRole.admin)
    monkeypatch.setattr(neo4j_module, "_neo4j_driver", None)
    monkeypatch.setattr(
        "app.domains.graph.repositories.document_relation_queries._get_driver_and_settings",
        lambda: (None, None),
    )
    body = (await cov_client.get(STATUS, headers=headers)).json()
    assert body["graph_status"] == "unavailable"
    assert body["relations_total"] == 0


async def test_status_reports_an_unreadable_graph_without_failing(
    cov_client: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    org = await seed_org(db_session)
    _, headers = await seed_user(db_session, org, OrganizationRole.admin)

    async def broken(organization_id: UUID | str) -> stats.RelationCounts:
        raise GraphReadFailed("relation_counts")

    monkeypatch.setattr("app.application.graph.relation_status.relation_counts", broken)
    body = (await cov_client.get(STATUS, headers=headers)).json()
    assert body["graph_status"] == "unavailable"
    assert (body["relations_by_type"], body["relations_total"]) == ({}, 0)
    assert body["last_relation_change_at"] is None


async def test_roles_authentication_and_graph_switch(
    cov_client: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    org = await seed_org(db_session)
    _, member = await seed_user(db_session, org, OrganizationRole.member)
    _, viewer = await seed_user(db_session, org, OrganizationRole.viewer)
    _, owner = await seed_user(db_session, org, OrganizationRole.owner)
    for headers in (member, viewer):
        assert (await cov_client.get(STATUS, headers=headers)).status_code == 403
        assert (await cov_client.post(BACKFILL, headers=headers)).status_code == 403
    assert (await cov_client.get(STATUS)).status_code in {401, 403}
    assert (await cov_client.post(BACKFILL)).status_code in {401, 403}
    monkeypatch.setattr(settings, "enterprise_graph_enabled", False)
    for call in (cov_client.get(STATUS, headers=owner), cov_client.post(BACKFILL, headers=owner)):
        resp = await call
        assert (resp.status_code, resp.json()["detail"]) == (503, "enterprise_graph_disabled")


async def test_fixed_paths_win_over_the_relation_id_routes(
    cov_client: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    org = await seed_org(db_session)
    _, headers = await seed_user(db_session, org, OrganizationRole.admin)
    monkeypatch.setattr(neo4j_module, "_neo4j_driver", QueryFakeGraph())

    async def counts(organization_id: UUID | str) -> stats.RelationCounts:
        return stats.RelationCounts({}, None)

    monkeypatch.setattr("app.application.graph.relation_status.relation_counts", counts)
    resp = await cov_client.get(STATUS, headers=headers)
    assert resp.status_code == 200 and "graph_status" in resp.json()


async def test_backfill_start_returns_a_job_and_queues_the_first_batch(
    cov_client: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    published: list[Any] = []

    async def fake_publish(session: AsyncSession) -> list[Any]:
        published.append(session)
        return []

    monkeypatch.setattr(
        "app.interfaces.http.admin_graph_relation_ops.outbox.publish_after_commit", fake_publish
    )
    org = await seed_org(db_session)
    _, headers = await seed_user(db_session, org, OrganizationRole.admin)
    resp = await cov_client.post(BACKFILL, headers=headers)
    assert resp.status_code == 202
    body = resp.json()
    assert body["status"] == "queued"
    job_id = UUID(body["job_id"])
    rows = (await db_session.execute(select(OutboxMessage))).scalars().all()
    assert len(rows) == 1
    assert rows[0].task_name == "documents.graph_relations_backfill"
    assert rows[0].organization_id == org.id
    assert rows[0].kwargs == {
        "organization_id": str(org.id),
        "job_id": str(job_id),
        "after_id": None,
    }
    assert published
    audit = (
        (
            await db_session.execute(
                select(AuditLog).where(AuditLog.action == "admin.graph.relations.backfill_started")
            )
        )
        .scalars()
        .all()
    )
    assert len(audit) == 1 and audit[0].organization_id == org.id
    again = (await cov_client.post(BACKFILL, headers=headers)).json()
    assert again["job_id"] != body["job_id"]


async def test_backfill_batches_resume_from_the_cursor_and_chain(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "graph_backfill_batch_size", 2)
    monkeypatch.setattr(settings, "graph_backfill_delay_seconds", 30)
    org = await seed_org(db_session)
    user, _ = await seed_user(db_session, org, OrganizationRole.admin)
    docs = await _docs(db_session, org, user, 5)
    await _docs(db_session, org, user, 2, status="deleted")
    other = await seed_org(db_session, "Other")
    other_user, _ = await seed_user(db_session, other, OrganizationRole.admin)
    await _docs(db_session, other, other_user, 3)
    job = uuid4()
    ids = sorted(d.id for d in docs)

    seen: list[UUID] = []
    cursor: UUID | None = None
    for round_number in range(3):
        before = datetime.now(UTC)
        batch = await relation_backfill.run_backfill_batch(
            db_session, organization_id=org.id, job_id=job, after_id=cursor
        )
        await db_session.commit()
        seen.extend(ids[len(seen) : len(seen) + 2])
        if round_number < 2:
            assert batch.queued == 2 and batch.next_cursor == ids[len(seen) - 1]
            chained = (
                await db_session.execute(
                    select(OutboxMessage).where(
                        OutboxMessage.dedupe_key == f"graph_backfill:{job}:{batch.next_cursor}"
                    )
                )
            ).scalar_one()
            assert chained.available_at.replace(tzinfo=UTC) >= before + timedelta(seconds=29)
            assert chained.kwargs["after_id"] == str(batch.next_cursor)
            cursor = batch.next_cursor
        else:
            assert (batch.queued, batch.next_cursor) == (1, None)
    syncs = (
        (
            await db_session.execute(
                select(OutboxMessage).where(
                    OutboxMessage.task_name == "documents.graph_relations_sync"
                )
            )
        )
        .scalars()
        .all()
    )
    assert {row.kwargs["document_id"] for row in syncs} == {str(i) for i in ids}
    assert {row.organization_id for row in syncs} == {org.id}
    # a retried batch queues no duplicates
    await relation_backfill.run_backfill_batch(
        db_session, organization_id=org.id, job_id=job, after_id=None
    )
    await db_session.commit()
    count = len(
        (
            await db_session.execute(
                select(OutboxMessage).where(
                    OutboxMessage.task_name == "documents.graph_relations_sync"
                )
            )
        )
        .scalars()
        .all()
    )
    assert count == 5


def test_backfill_task_runs_one_batch_and_respects_the_switch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[dict[str, Any]] = []

    async def fake_task(factory: Any, **kwargs: Any) -> relation_backfill.BackfillBatch:
        calls.append(kwargs)
        return relation_backfill.BackfillBatch(queued=3, next_cursor=uuid4())

    monkeypatch.setattr(graph_relation_tasks, "run_backfill_task", fake_task)
    org, job, cursor = uuid4(), uuid4(), uuid4()
    result = graph_relation_tasks.backfill_document_relations_task.run(
        organization_id=str(org), job_id=str(job), after_id=str(cursor)
    )
    assert result == {"queued": 3, "finished": False}
    assert calls == [{"organization_id": org, "job_id": job, "after_id": cursor}]
    first = graph_relation_tasks.backfill_document_relations_task.run(
        organization_id=str(org), job_id=str(job)
    )
    assert first["queued"] == 3 and calls[1]["after_id"] is None


async def test_backfill_task_wrapper_commits_and_skips_while_the_graph_is_off(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    org = await seed_org(db_session)
    user, _ = await seed_user(db_session, org, OrganizationRole.admin)
    await _docs(db_session, org, user, 1)

    class _Factory:
        def __call__(self) -> "_Factory":
            return self

        async def __aenter__(self) -> AsyncSession:
            return db_session

        async def __aexit__(self, *_: object) -> None:
            return None

    batch = await relation_backfill.run_backfill_task(
        _Factory(), organization_id=org.id, job_id=uuid4(), after_id=None
    )
    assert (batch.queued, batch.next_cursor) == (1, None)
    monkeypatch.setattr(settings, "enterprise_graph_enabled", False)
    off = await relation_backfill.run_backfill_task(
        _Factory(), organization_id=org.id, job_id=uuid4(), after_id=None
    )
    assert (off.queued, off.next_cursor) == (0, None)


async def test_relation_counts_query_is_organization_bound(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: list[Any] = []

    async def fake_run(name: str, org: str, queries: list[Any]) -> list[list[dict[str, Any]]]:
        captured.append((name, org, queries))
        return [
            [
                {"relation_type": "SIMILAR_TO", "count": 3, "last_changed_at": "2026-12-01"},
                {"relation_type": "REFERENCES", "count": 1, "last_changed_at": "2026-12-02"},
                {"relation_type": "SUPERSEDES", "count": 2, "last_changed_at": None},
            ]
        ]

    monkeypatch.setattr(stats, "_run", fake_run)
    org = uuid4()
    counts = await stats.relation_counts(org)
    assert counts.by_type == {"SIMILAR_TO": 3, "REFERENCES": 1, "SUPERSEDES": 2}
    assert counts.last_changed_at == "2026-12-02"
    name, seen_org, queries = captured[0]
    cypher, params = queries[0]
    assert (name, seen_org, params) == ("relation_counts", str(org), {"organization_id": str(org)})
    assert cypher.count("$organization_id") == 3
    assert "HAS_CHUNK" not in cypher and "IN_COLLECTION" not in cypher

    async def empty(name: str, org: str, queries: list[Any]) -> list[list[dict[str, Any]]]:
        return []

    monkeypatch.setattr(stats, "_run", empty)
    nothing = await stats.relation_counts(org)
    assert (nothing.by_type, nothing.last_changed_at) == ({}, None)


def test_principal_identifiers_that_are_not_uuids() -> None:
    from fastapi import HTTPException

    from app.auth.models import AuthenticatedPrincipal
    from app.interfaces.http import admin_graph_relation_ops as ops

    principal = AuthenticatedPrincipal(
        user_id="svc", organization_id="not-a-uuid", roles=["admin"], auth_provider="app"
    )
    with pytest.raises(HTTPException) as caught:
        ops._org_id(principal)
    assert (caught.value.status_code, caught.value.detail) == (403, "invalid_organization_context")
    assert ops._user_id(principal) is None
