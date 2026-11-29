"""Stage-task guards: missing document, tenant mismatch, lost artifacts (coverage round 2)."""

from __future__ import annotations

from contextlib import asynccontextmanager
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
from ingestion_golden_support import (
    FakeEmbeddings,  # noqa: F401  (sets the strict-settings environment first)
)

from app.workers import document_tasks
from app.workers.base_task import PermanentTaskError, TenantMismatchError
from app.workers.ingestion import stage_task
from app.workers.ingestion.stages.base import StageName
from app.workers.ingestion.store import COMPLETED, StageRecord


class FakeStore:
    def __init__(self, records: dict[str, StageRecord], parts: set[int] | None = None) -> None:
        self.records = records
        self.parts = parts or set()
        self.reset_stages: list[Any] = []

    async def load(self) -> dict[str, StageRecord]:
        return self.records

    async def artifact_parts(self, stage: Any) -> set[int]:
        return self.parts

    async def reset(self, stage: Any) -> None:
        self.reset_stages.append(stage)


def record(status: str = COMPLETED, **metrics: Any) -> StageRecord:
    return StageRecord(stage="x", status=status, metrics=metrics)


def install(monkeypatch: pytest.MonkeyPatch, document: Any, store: FakeStore | None = None) -> None:
    class Repo:
        async def get_document_by_id(self, session: Any, **_: Any) -> Any:
            return document

    @asynccontextmanager
    async def session_local() -> Any:
        yield None

    monkeypatch.setattr(document_tasks, "SessionLocal", session_local)
    monkeypatch.setattr(document_tasks, "_document_repository", Repo())
    monkeypatch.setattr(document_tasks, "_make_chunking_service", lambda config: object())
    if store is not None:
        monkeypatch.setattr(stage_task, "make_store", lambda *a, **k: store)


def message(**kw: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "document_id": str(uuid4()),
        "organization_id": str(uuid4()),
        "user_id": None,
        "request_id": None,
        "run_id": "run-1",
        "claim_token": "claim-1",
    }
    base.update(kw)
    return base


def document(org: str, claim: str | None = "claim-1") -> Any:
    return SimpleNamespace(id=uuid4(), organization_id=org, processing_task_id=claim)


def test_options_reject_an_invalid_chunking_profile() -> None:
    def reject(config: Any) -> None:
        raise ValueError("overlap too large")

    deps = SimpleNamespace(make_chunking_service=reject)
    with pytest.raises(PermanentTaskError, match="Invalid chunking_profile_config: overlap"):
        stage_task._options(deps, {"chunking_profile_config": {"x": 1}})  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_missing_document_checks_tenant_then_is_superseded(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    install(monkeypatch, None)
    checked: list[Any] = []

    async def check(document_id: Any, organization_id: Any) -> None:
        checked.append((document_id, organization_id))

    monkeypatch.setattr(stage_task, "check_document_tenant", check)
    kw = message()
    plan = await stage_task.run_stage_message(
        StageName.extract, kw, message_id="m1", will_retry=lambda exc: False
    )
    assert plan.result["status"] == "superseded" and plan.dispatch == []
    assert checked and str(checked[0][0]) == kw["document_id"]
    assert checked[0][1] == kw["organization_id"]

    async def mismatch(document_id: Any, organization_id: Any) -> None:
        raise TenantMismatchError()

    monkeypatch.setattr(stage_task, "check_document_tenant", mismatch)
    with pytest.raises(TenantMismatchError):
        await stage_task.run_stage_message(
            StageName.extract, kw, message_id="m1", will_retry=lambda exc: False
        )


@pytest.mark.asyncio
async def test_document_of_another_organisation_is_rejected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    install(monkeypatch, document(str(uuid4())), FakeStore({}))
    with pytest.raises(TenantMismatchError):
        await stage_task.run_stage_message(
            StageName.extract, message(), message_id="m1", will_retry=lambda exc: False
        )


@pytest.mark.asyncio
async def test_stale_claim_is_superseded(monkeypatch: pytest.MonkeyPatch) -> None:
    kw = message()
    install(monkeypatch, document(kw["organization_id"], claim="someone-else"), FakeStore({}))
    plan = await stage_task.run_stage_message(
        StageName.extract, kw, message_id="m1", will_retry=lambda exc: False
    )
    assert plan.result["status"] == "superseded"
    assert plan.result["reason"] == "claim_moved"


@pytest.mark.asyncio
async def test_lost_producer_artifacts_rerun_the_producer(monkeypatch: pytest.MonkeyPatch) -> None:
    kw = message()
    store = FakeStore({StageName.extract: record(artifact_parts=3)}, parts={0})
    install(monkeypatch, document(kw["organization_id"]), store)
    plan = await stage_task.run_stage_message(
        StageName.chunk, kw, message_id="m1", will_retry=lambda exc: False
    )
    assert plan.result["status"] == "rerun_producer"
    assert store.reset_stages == [StageName.extract]
    assert [stage for stage, _ in plan.dispatch] == [StageName.extract]


@pytest.mark.asyncio
async def test_artifacts_lost_detection() -> None:
    store = FakeStore({}, parts={0, 1})
    assert await stage_task._artifacts_lost(store, None, StageName.extract) is False
    assert await stage_task._artifacts_lost(store, record("failed"), StageName.extract) is False
    assert await stage_task._artifacts_lost(store, record(), StageName.extract) is False
    assert (
        await stage_task._artifacts_lost(store, record(artifact_parts=2), StageName.extract)
        is False
    )
    assert (
        await stage_task._artifacts_lost(store, record(artifact_parts=3), StageName.extract) is True
    )


@pytest.mark.asyncio
async def test_stage_error_telemetry_depends_on_retry(monkeypatch: pytest.MonkeyPatch) -> None:
    opened: list[dict[str, Any]] = []
    recorded: list[dict[str, Any]] = []

    class Recorder:
        async def fail_stage_if_open(self, **kwargs: Any) -> None:
            opened.append(kwargs)

    async def record_failure(ctx: Any, exc: Exception, **kwargs: Any) -> None:
        recorded.append(kwargs)

    monkeypatch.setattr(stage_task, "_record_failure", record_failure)
    ctx = SimpleNamespace(recorder=Recorder(), current_stage="chunk")
    kw = {"organization_id": "org-1", "user_id": "user-1"}
    await stage_task._on_stage_error(ctx, RuntimeError("x"), retried=True, kw=kw)  # type: ignore[arg-type]
    assert opened == [{"stage": "chunk", "error_message": "RuntimeError", "error_details": {}}]
    assert recorded == []
    await stage_task._on_stage_error(ctx, RuntimeError("x"), retried=False, kw=kw)  # type: ignore[arg-type]
    assert recorded == [{"organization_id": "org-1", "user_id": "user-1"}]
