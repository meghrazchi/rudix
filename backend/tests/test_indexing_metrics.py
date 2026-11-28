"""Document indexing metrics from staged ingestion (0.9.0, D1; 0.8.0 open point).

Runs the real chain (eager Celery, fakes for storage, embeddings and the vector store) with
``METRICS_ENABLED`` and checks ``rudix_document_indexing_jobs_total`` and
``rudix_document_indexing_duration_seconds`` after a run, a redelivery, a redelivery after
the finalize commit, and a failed run that is retried.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from ingestion_chain_support import (
    TEXT,
    ChainHarness,
    WorkerKilled,
    chain,  # noqa: F401  (fixture)
    state,
)
from ingestion_golden_support import ingestion_env  # noqa: F401  (fixture)

from app.core import metrics
from app.core.config import settings
from app.models.enums import DocumentStatus
from app.workers import document_tasks
from app.workers.ingestion import indexing_metrics
from app.workers.ingestion.stages import finalize as finalize_module
from app.workers.ingestion.stages.base import StageName

PROFILE = {"strategy": "token_recursive", "chunk_size_tokens": 25, "chunk_overlap_tokens": 5}
PRE_FINALIZE_STAGES = ("extract", "clean_detect", "dlp", "chunk", "embed", "index", "finalize")


def _sum(name: str, **labels: str) -> float:
    total = 0.0
    for family in metrics.registry.collect():
        for sample in family.samples:
            if sample.name == name and all(sample.labels.get(k) == v for k, v in labels.items()):
                total += sample.value
    return total


def _snapshot() -> dict[str, float]:
    jobs = "rudix_document_indexing_jobs_total"
    count = "rudix_document_indexing_duration_seconds_count"
    snap = {
        "success": _sum(jobs, status="success", task_type="document.process"),
        "failed": _sum(jobs, status="failed"),
        "total": _sum(count, stage="total"),
        "chunks": _sum("rudix_document_chunks_generated_count"),
    }
    for stage in PRE_FINALIZE_STAGES:
        snap[stage] = _sum(count, stage=stage)
    return snap


def _delta(before: dict[str, float]) -> dict[str, float]:
    after = _snapshot()
    return {key: after[key] - before[key] for key in before}


@pytest.fixture(autouse=True)
def _metrics_on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "metrics_enabled", True)


def test_staged_run_counts_success_once_with_stage_and_total_durations(
    chain: ChainHarness,  # noqa: F811
) -> None:
    seeded = chain.env.seed()
    before = _snapshot()
    chain.process(seeded, chunking_profile_config=PROFILE)
    assert chain.env.run_async(state(chain.env, seeded))["status"] == DocumentStatus.indexed.value
    delta = _delta(before)
    assert delta["success"] == 1
    assert delta["failed"] == 0
    assert delta["total"] == 1
    assert delta["chunks"] == 1
    for stage in PRE_FINALIZE_STAGES:
        assert delta[stage] == 1, stage

    # Every stage message delivered again is a no-op for the metrics too.
    again = _snapshot()
    for message in list(chain.messages):
        chain.redeliver(message, task_id=f"{message.task_id}-dup")
    assert all(value == 0 for value in _delta(again).values())


def test_redelivery_after_the_finalize_commit_does_not_count_twice(
    chain: ChainHarness,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seeded = chain.env.seed()
    armed = {"on": True}
    original = finalize_module.after_commit

    async def _die_after_commit(ctx: object) -> None:
        await original(ctx)  # type: ignore[arg-type]
        if armed["on"]:
            armed["on"] = False
            raise WorkerKilled()

    monkeypatch.setattr(finalize_module, "after_commit", _die_after_commit)
    before = _snapshot()
    with pytest.raises(WorkerKilled):
        chain.process(seeded, chunking_profile_config=PROFILE)
    chain.redeliver(chain.last(StageName.finalize))
    assert chain.env.run_async(state(chain.env, seeded))["status"] == DocumentStatus.indexed.value
    delta = _delta(before)
    assert delta["success"] == 1
    assert delta["total"] == 1
    # The killed delivery never returned to the stage runner and the redelivery skipped the
    # committed stage, so finalize has no stage duration; the job and total still count once.
    assert delta["finalize"] == 0


def test_terminal_failure_counts_failed_and_the_retry_counts_success(
    chain: ChainHarness,  # noqa: F811
) -> None:
    env = chain.env
    seeded = env.seed()

    def _fail(call_index: int) -> None:
        if call_index == 1:
            from app.domains.documents.services.embedding_service import (
                PermanentEmbeddingError,
            )

            raise PermanentEmbeddingError("provider rejected the input")

    env.fakes.embeddings.before_call = _fail
    before = _snapshot()
    chain.process(seeded, chunking_profile_config=PROFILE)
    failed = env.run_async(state(env, seeded))
    assert failed["status"] == DocumentStatus.failed.value
    delta = _delta(before)
    assert delta["failed"] == 1
    assert delta["success"] == 0
    assert delta["total"] == 0
    assert delta["embed"] == 0  # a failed stage observes no duration

    env.fakes.embeddings.before_call = None
    job_id = failed["failed_jobs"][0][2]
    chain.process(
        seeded, task_id="dashboard-retry", job_id=str(job_id), chunking_profile_config=PROFILE
    )
    assert env.run_async(state(env, seeded))["status"] == DocumentStatus.indexed.value
    delta = _delta(before)
    assert delta["failed"] == 1
    assert delta["success"] == 1
    assert delta["total"] == 1
    # Stages completed before the failure are not observed again on the resumed run.
    assert delta["extract"] == 1
    assert delta["embed"] == 1


def test_inline_mode_counts_once(ingestion_env: Any) -> None:  # noqa: F811
    env = ingestion_env
    env.set_content(TEXT.encode())
    seeded = env.seed()
    ids = {"organization_id": str(seeded.organization_id), "user_id": str(seeded.user_id)}
    before = _snapshot()
    env.run_task(document_tasks.process_document, seeded.document_id, task_id="inline-1", **ids)
    assert env.run_async(state(env, seeded))["status"] == DocumentStatus.indexed.value
    delta = _delta(before)
    assert delta["success"] == 1
    assert delta["total"] == 1


def test_helpers() -> None:
    assert indexing_metrics.task_type_for("reindex", None) == "document.reindex"
    assert indexing_metrics.task_type_for(None, "documents.reindex") == "document.reindex"
    assert indexing_metrics.task_type_for("process", "documents.process") == "document.process"
    created = datetime(2026, 1, 1, tzinfo=UTC)
    claimed = created + timedelta(days=3)
    doc = SimpleNamespace(created_at=created, processing_started_at=claimed)
    assert indexing_metrics.queued_at(doc, "document.process") == created
    assert indexing_metrics.queued_at(doc, "document.reindex") == claimed
    unclaimed = SimpleNamespace(created_at=created, processing_started_at=None)
    assert indexing_metrics.queued_at(unclaimed, "document.reindex") == created
    assert indexing_metrics.queued_at(SimpleNamespace(), "document.process") is None


def test_record_indexed_without_start_counts_without_total(monkeypatch: pytest.MonkeyPatch) -> None:
    before = _snapshot()
    indexing_metrics.record_indexed(
        task_type="document.process", file_type=None, started_at=None, chunk_metrics=None
    )
    delta = _delta(before)
    assert delta["success"] == 1
    assert delta["total"] == 0
    assert delta["chunks"] == 0
    naive = datetime(2026, 1, 1)
    indexing_metrics.record_indexed(
        task_type="document.process",
        file_type="pdf",
        started_at=naive,
        chunk_metrics={"chunk_count": 4, "strategy_name": "token_recursive"},
        now=datetime(2026, 1, 1, 0, 0, 30, tzinfo=UTC),
    )
    assert (
        _sum("rudix_document_indexing_duration_seconds_sum", stage="total", file_type="pdf") >= 30.0
    )


def test_helpers_are_quiet_when_metrics_are_off(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "metrics_enabled", False)
    before = _snapshot()
    indexing_metrics.record_terminal_failure(task_type="document.process", file_type="pdf")
    indexing_metrics.observe_stage(stage="extract", file_type="pdf", seconds=1.0)
    assert all(value == 0 for value in _delta(before).values())
