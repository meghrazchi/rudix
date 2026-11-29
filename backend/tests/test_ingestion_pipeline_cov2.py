"""Pipeline and stage-store edge cases (coverage round 2)."""

from __future__ import annotations

from contextlib import asynccontextmanager
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
from ingestion_golden_support import (
    FakeEmbeddings,  # noqa: F401  (sets the strict-settings environment first)
)
from sqlalchemy.ext.asyncio import AsyncSession
from test_ingestion_store import _factory, _seed_document

from app.workers import document_tasks
from app.workers.ingestion import pipeline
from app.workers.ingestion.options import IngestionOptions
from app.workers.ingestion.stages.base import StageName
from app.workers.ingestion.store import COMPLETED, DbStageStore, StageRecord

pytestmark = pytest.mark.both_dialects


@pytest.mark.asyncio
async def test_run_after_finalize_ignores_a_missing_document(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class Repo:
        async def get_document_by_id(self, session: Any, **_: Any) -> None:
            return None

    @asynccontextmanager
    async def session_local() -> Any:
        yield None

    monkeypatch.setattr(document_tasks, "SessionLocal", session_local)
    monkeypatch.setattr(document_tasks, "_document_repository", Repo())
    ran: list[Any] = []

    async def run_inline(ctx: Any, stages: Any) -> None:
        ran.append(stages)

    monkeypatch.setattr(pipeline, "run_inline", run_inline)
    await pipeline.run_after_finalize(
        str(uuid4()),
        request_id=None,
        organization_id=None,
        user_id=None,
        options=IngestionOptions(pipeline_type="document.process", chunking_service=object()),  # type: ignore[arg-type]
        run_id="run-1",
        claim_token="claim",
    )
    assert ran == []


@pytest.mark.asyncio
async def test_resume_completed_replays_on_skip_of_finished_stages(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    skipped: list[tuple[str, dict[str, Any]]] = []

    async def on_skip(ctx: Any, metrics: dict[str, Any]) -> None:
        skipped.append(("chunk", metrics))

    stages = [
        SimpleNamespace(name=StageName.chunk, on_skip=on_skip),
        SimpleNamespace(name=StageName.embed, on_skip=on_skip),
        SimpleNamespace(name=StageName.dlp, on_skip=None),
        SimpleNamespace(name=StageName.graph_extract, on_skip=on_skip),
    ]
    after_commits: list[Any] = []

    async def after_commit(ctx: Any) -> None:
        after_commits.append(ctx)

    monkeypatch.setattr(pipeline, "build_stages", lambda options: stages)
    monkeypatch.setattr(pipeline, "after_commit", after_commit)
    ctx = SimpleNamespace(
        metrics={},
        options=SimpleNamespace(persist_document_state=False),
        claim_token=None,
    )
    records = {
        StageName.chunk: StageRecord(stage="chunk", status=COMPLETED, metrics={"chunks": 4}),
        StageName.embed: StageRecord(stage="embed", status="failed", metrics={}),
        StageName.graph_extract: StageRecord(
            stage="graph_extract", status=COMPLETED, metrics={"g": 1}
        ),
    }
    await pipeline._resume_completed(ctx, records)  # type: ignore[arg-type]
    # Only completed pre-finalize stages with a hook are replayed.
    assert skipped == [("chunk", {"chunks": 4})]
    assert ctx.metrics["chunk"] == {"chunks": 4} and ctx.metrics["graph_extract"] == {"g": 1}
    assert after_commits == [ctx]


@pytest.mark.asyncio
async def test_merge_metrics_ignores_unknown_stage_rows(db_session: AsyncSession) -> None:
    org_id, document_id = await _seed_document(db_session)
    store = DbStageStore(
        _factory(db_session), organization_id=org_id, document_id=document_id, run_id="run-x"
    )
    # No row for the stage: nothing is created and nothing raises.
    await store.merge_metrics("extract", {"pipeline_run_id": "p"})
    assert await store.load() == {}
    await store.lease("extract", owner="m1")
    await store.merge_metrics("extract", {"pipeline_run_id": "p"})
    assert (await store.load())["extract"].metrics["pipeline_run_id"] == "p"
