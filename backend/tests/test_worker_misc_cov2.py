"""Edge cases across retention, billing, queue metrics, vector index, compaction, dead letters."""

from __future__ import annotations

import json
from collections import defaultdict
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.vector_index.services import lifecycle_service, reindex_service
from app.models.billing import BillingSubscription
from app.models.failed_job import FailedJob
from app.workers import (
    billing_tasks,
    dead_letter,
    metrics_compaction,
    queue_metrics,
    retention_tasks,
    vector_index_tasks,
)
from app.workers.base_task import PermanentTaskError, TransientTaskError
from app.workers.evaluation import comparison
from tests.billing_support import seed_org_user

# ── retention_tasks ───────────────────────────────────────────────────────────


class _MaintSession:
    def __init__(self) -> None:
        self.rolled_back = False

    async def connection(self) -> str:
        return "conn"

    async def rollback(self) -> None:
        self.rolled_back = True


def _close_run(result: Any) -> Any:
    def fake(coro: Any) -> Any:
        coro.close()
        return result

    return fake


async def test_report_after_failure_reports_missing_partition(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = _MaintSession()

    @asynccontextmanager
    async def maint() -> Any:
        yield session

    seen: list[tuple[Any, ...]] = []

    async def fake_report(conn: Any, table: str, *, now: datetime) -> None:
        seen.append((conn, table, now))

    monkeypatch.setattr(retention_tasks, "maintenance_session", maint)
    monkeypatch.setattr(retention_tasks, "report_missing_partition", fake_report)
    now = datetime.now(UTC)
    await retention_tasks._report_after_failure("audit_logs", now=now)
    assert seen == [("conn", "audit_logs", now)]
    assert session.rolled_back is True


def test_retention_beat_tasks_run_through_run_async(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(retention_tasks, "run_async", _close_run({"ok": 1}))
    assert retention_tasks.purge_retention.run() == {"ok": 1}
    assert retention_tasks.ensure_partitions.run() == {"ok": 1}


# ── billing_tasks._enforce_one ────────────────────────────────────────────────


async def test_enforce_one_ignores_missing_inactive_and_in_grace_subscriptions(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    @asynccontextmanager
    async def same() -> Any:
        yield db_session

    monkeypatch.setattr(billing_tasks, "session_factory", same)
    org, _ = await seed_org_user(db_session)
    now = datetime.now(UTC)
    active = BillingSubscription(
        organization_id=org.id,
        provider="stripe",
        provider_subscription_id="sub_active",
        plan_key="team",
        status="active",
    )
    in_grace = BillingSubscription(
        organization_id=org.id,
        provider="stripe",
        provider_subscription_id="sub_grace",
        plan_key="team",
        status="past_due",
        grace_until=now + timedelta(days=2),
    )
    no_grace = BillingSubscription(
        organization_id=org.id,
        provider="stripe",
        provider_subscription_id="sub_nograce",
        plan_key="team",
        status="unpaid",
        grace_until=None,
    )
    db_session.add_all([active, in_grace, no_grace])
    await db_session.commit()

    assert await billing_tasks._enforce_one(uuid4(), now) is False
    assert await billing_tasks._enforce_one(active.id, now) is False
    assert await billing_tasks._enforce_one(in_grace.id, now) is False
    assert await billing_tasks._enforce_one(no_grace.id, now) is False


# ── queue_metrics ─────────────────────────────────────────────────────────────


def test_sample_queue_depths_survives_failing_channel_close(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gauges: list[tuple[str, int, int]] = []
    monkeypatch.setattr(queue_metrics, "set_queue_depth", lambda *a: gauges.append(a))

    class Channel:
        def queue_declare(self, queue: str, passive: bool) -> tuple[str, int, int]:
            if queue == "missing":
                raise RuntimeError("404")
            return queue, 4, 2

        def close(self) -> None:
            raise OSError("already closed")

    class Connection:
        def channel(self) -> Channel:
            return Channel()

    result = queue_metrics.sample_queue_depths(Connection(), ["missing", "documents"])
    assert result == {"missing": None, "documents": 4}
    assert gauges == [("documents", 4, 2)]


# ── vector_index_tasks ────────────────────────────────────────────────────────


def test_build_task_maps_build_mismatch_to_transient(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(coro: Any) -> Any:
        coro.close()
        raise reindex_service.VectorIndexBuildError("mismatch")

    monkeypatch.setattr(vector_index_tasks, "run_async", boom)
    with pytest.raises(TransientTaskError, match="document mismatch"):
        vector_index_tasks.build_vector_index.run(generation=2, max_pages=1)


def test_build_task_maps_lifecycle_error_to_permanent(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(coro: Any) -> Any:
        coro.close()
        raise lifecycle_service.VectorIndexLifecycleError("not_building")

    monkeypatch.setattr(vector_index_tasks, "run_async", boom)
    with pytest.raises(PermanentTaskError):
        vector_index_tasks.build_vector_index.run(generation=2, max_pages=1)


# ── metrics_compaction ────────────────────────────────────────────────────────


def test_compactor_run_loops_until_stopped(tmp_path: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    compactor = metrics_compaction.Compactor(str(tmp_path), interval=0.0)
    calls: list[int] = []

    def fake_once() -> Any:
        calls.append(1)
        if len(calls) == 3:
            compactor._stop.set()
        return metrics_compaction.CompactionResult()

    monkeypatch.setattr(compactor, "run_once", fake_once)
    compactor._run()
    assert len(calls) == 3


# ── evaluation comparison ─────────────────────────────────────────────────────


def test_summarize_dimension_skips_buckets_without_scores() -> None:
    buckets: defaultdict[str, list[tuple[str, float]]] = defaultdict(list)
    buckets["empty"] = []
    buckets["pdf"] = [("a", 0.5), ("b", 0.9), ("b", 0.7)]
    summary = comparison._summarize_dimension(buckets)
    assert "empty" not in summary
    assert summary["pdf"] == {"label": "b", "score": 0.8, "question_count": 2}


# ── dead_letter ───────────────────────────────────────────────────────────────


def test_decode_body_rejects_non_text_body() -> None:
    message = SimpleNamespace(content_type="application/json", body=12345)
    with pytest.raises(dead_letter.MalformedDeadLetter, match="body is not text"):
        dead_letter._decode_body(message)
    ok = SimpleNamespace(content_type="application/json", body=json.dumps({"a": 1}).encode())
    assert dead_letter._decode_body(ok) == {"a": 1}


async def test_persist_dead_letter_uses_default_session_factory(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    import app.db.session as session_module

    @asynccontextmanager
    async def factory() -> Any:
        yield db_session

    monkeypatch.setattr(session_module, "SessionLocal", factory)
    org = uuid4()
    record = dead_letter.DeadLetterRecord(
        task_id="dl-1",
        task_name="documents.process",
        organization_id=org,
        original_queue="documents",
        reason="rejected",
        death_count=1,
        kwargs={},
        document_id=None,
    )
    assert await dead_letter.persist_dead_letter(record) is True
    assert await dead_letter.persist_dead_letter(record) is False
    rows = (await db_session.execute(select(FailedJob))).scalars().all()
    assert len(rows) == 1 and rows[0].organization_id == org and isinstance(rows[0].id, UUID)
