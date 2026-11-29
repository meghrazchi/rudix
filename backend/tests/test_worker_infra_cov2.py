"""Worker infrastructure edge cases: failed-job persistence, celery signals, dead letters."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest

from app.workers import base_task, celery_app


def test_safe_error_message_redacts_ids_and_truncates() -> None:
    uid = uuid4()
    assert base_task._safe_error_message(RuntimeError(f"doc {uid} missing")) == "doc <id> missing"
    long = base_task._safe_error_message(RuntimeError("x" * 900))
    assert len(long) == 501 and long.endswith("…")


class _Factory:
    def __init__(self) -> None:
        self.jobs: list[Any] = []

    def __call__(self) -> Any:
        factory = self

        class Ctx:
            async def __aenter__(self) -> Any:
                return self

            async def __aexit__(self, *a: object) -> None:
                return None

            def add(self, job: Any) -> None:
                factory.jobs.append(job)

            async def commit(self) -> None:
                return None

        return Ctx()


async def _persist(**overrides: Any) -> None:
    kwargs: dict[str, Any] = {
        "task_id": "t1",
        "task_name": "documents.process",
        "organization_id": str(uuid4()),
        "document_id": None,
        "job_id": None,
        "queue_name": "documents",
        "exc": RuntimeError("boom"),
        "attempt_count": 2,
    }
    kwargs.update(overrides)
    await base_task._persist_failed_job(**kwargs)


async def test_persist_failed_job_skips_missing_or_invalid_organization(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    factory = _Factory()
    monkeypatch.setattr("app.db.session.SessionLocal", factory)
    await _persist(organization_id=None)
    await _persist(organization_id="not-a-uuid")
    assert factory.jobs == []


async def test_persist_failed_job_records_document_entity_only_when_valid(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    factory = _Factory()
    monkeypatch.setattr("app.db.session.SessionLocal", factory)
    doc = uuid4()
    await _persist(document_id=str(doc))
    await _persist(document_id="garbage", task_name="evaluations.run")
    first, second = factory.jobs
    assert (first.entity_type, first.entity_id, first.job_type) == (
        "document",
        doc,
        "extraction",
    )
    assert first.is_retryable is True and first.attempt_count == 2
    assert (second.entity_type, second.entity_id, second.job_type) == (None, None, "evaluation")


def test_celery_reconcile_vector_index_swallows_startup_errors(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    from app.domains.vector_index.services import startup
    from app.workers import async_runtime

    async def boom() -> None:
        raise RuntimeError("qdrant down")

    monkeypatch.setattr(startup, "reconcile_on_startup", boom)
    monkeypatch.setattr(async_runtime, "run_async", lambda coro: __import__("asyncio").run(coro))
    with caplog.at_level("WARNING"):
        celery_app._reconcile_vector_index()
    assert "worker.vector_index_reconcile_failed: RuntimeError" in caplog.text


def test_task_retry_signal_records_metric_when_enabled(monkeypatch: pytest.MonkeyPatch) -> None:
    recorded: list[dict[str, Any]] = []
    monkeypatch.setattr(celery_app, "record_celery_task", lambda **kw: recorded.append(kw))
    request = SimpleNamespace(task="documents.process", delivery_info={"routing_key": "docs"})

    monkeypatch.setattr(celery_app, "is_metrics_enabled", lambda: False)
    celery_app._on_task_retry(request, "why")
    assert recorded == []

    monkeypatch.setattr(celery_app, "is_metrics_enabled", lambda: True)
    celery_app._on_task_retry(request, "why")
    celery_app._on_task_retry(SimpleNamespace(delivery_info={"routing_key": ""}), "why")
    assert recorded == [
        {"task_name": "documents.process", "queue": "docs", "status": "retry"},
        {"task_name": "unknown", "queue": "default", "status": "retry"},
    ]
