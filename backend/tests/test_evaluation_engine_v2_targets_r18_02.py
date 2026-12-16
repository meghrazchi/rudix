"""Run engine v2 (R18-02): comparison targets, index cleanup, selection, terminal failure."""

from __future__ import annotations

from typing import Any
from uuid import UUID

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.domains.evaluations.repositories.run_control import RunControlRepository
from app.models.evaluation import EvaluationResult, EvaluationRun, EvaluationRunItem
from app.workers import evaluation_tasks
from app.workers.evaluation.engine.entry import drive, mark_terminal_failure
from app.workers.evaluation_index_cleanup import EvalIndexCleanupResult
from tests.evaluation_engine_support import Env, make_env, seed
from tests.test_evaluation_worker import _fake_rerank_provider  # noqa: F401

_control = RunControlRepository()


def _targets() -> list[dict[str, Any]]:
    return [
        {
            "label": label,
            "chunking_profile_id": f"profile-{label}",
            "chunking_profile_config": {"strategy": "token_recursive"},
            "chunking_strategy": "token_recursive",
            "profile_version": f"cfg-{label}",
            "profile_source": "organization_profile",
        }
        for label in ("a", "b")
    ]


def _wire_corpus(
    monkeypatch: pytest.MonkeyPatch, *, fail_on_target: int | None = None
) -> list[str]:
    cleanups: list[str] = []

    async def prepare(
        *, evaluation_run_id: UUID, target_index: int, **_: Any
    ) -> tuple[str, evaluation_tasks.ChunkingCorpusStats]:
        if target_index == fail_on_target:
            raise RuntimeError("re-ingest failed")
        version = evaluation_tasks._build_target_index_version(
            evaluation_run_id=evaluation_run_id, target_index=target_index
        )
        stats = evaluation_tasks.ChunkingCorpusStats(1, 10.0, 0.0, 10, 10, {"pdf": 1}, {}, {})
        return version, stats

    async def cleanup(
        *, organization_id: UUID, document_ids: list[UUID], index_version: str
    ) -> EvalIndexCleanupResult:
        cleanups.append(index_version)
        return EvalIndexCleanupResult(index_version, len(document_ids), 2, 0, 0)

    monkeypatch.setattr(evaluation_tasks, "_prepare_chunking_target_corpus_async", prepare)
    monkeypatch.setattr(evaluation_tasks, "cleanup_eval_index_version_async", cleanup)
    return cleanups


async def _two_target_env(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> tuple[Env, str, UUID]:
    run_id, org_id, doc_id, chunk_id = await seed(
        db_session,
        ["q1", "q2"],
        config={"comparison_targets": _targets(), "run_engine": "v2"},
    )
    return make_env(db_session, monkeypatch, document_id=doc_id, chunk_id=chunk_id), run_id, org_id


async def _drive(run_id: str) -> dict[str, Any]:
    return await drive(run_id, request_id=None, organization_id=None, user_id=None)


@pytest.mark.asyncio
async def test_every_target_gets_items_results_and_its_own_cleanup(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    env, run_id, _ = await _two_target_env(db_session, monkeypatch)
    cleanups = _wire_corpus(monkeypatch)
    result = await _drive(run_id)
    assert result["status"] == "completed"
    run_hex = UUID(run_id).hex[:10]
    assert cleanups == [f"eval-{run_hex}-1", f"eval-{run_hex}-2"]
    rows = (
        await env.session.execute(
            select(EvaluationResult).where(EvaluationResult.evaluation_run_id == UUID(run_id))
        )
    ).scalars()
    assert sorted((r.target_index, r.trial) for r in rows) == [(0, 0), (0, 0), (1, 0), (1, 0)]
    summary = result["metrics_summary"]
    assert [t["label"] for t in summary["comparison_targets"]] == ["a", "b"]
    assert [e["index_version"] for e in summary["eval_index_cleanup"]] == cleanups
    assert summary["comparison_targets"][0]["chunk_count_total"] == 1


@pytest.mark.asyncio
async def test_index_is_cleaned_up_when_the_run_is_cancelled(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    env, run_id, org_id = await _two_target_env(db_session, monkeypatch)
    cleanups = _wire_corpus(monkeypatch)

    async def cancel(_question: str) -> None:
        async with evaluation_tasks.SessionLocal() as session:
            await _control.request_cancel(session, organization_id=org_id, run_id=UUID(run_id))
            await session.commit()

    env.retrieval.on_call = cancel
    result = await _drive(run_id)
    assert result["status"] == "cancelled"
    # Cancel removes the one index that was prepared; target 1 never was.
    assert len(cleanups) == 1
    pending = [
        row.status
        for row in (await env.session.execute(select(EvaluationRunItem))).scalars()
        if row.target_index == 1
    ]
    assert set(pending) == {"skipped"}


@pytest.mark.asyncio
async def test_index_stays_for_the_run_and_a_failed_prepare_cleans_its_own(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    env, run_id, org_id = await _two_target_env(db_session, monkeypatch)
    cleanups = _wire_corpus(monkeypatch, fail_on_target=1)
    with pytest.raises(RuntimeError, match="re-ingest failed"):
        await _drive(run_id)
    run_hex = UUID(run_id).hex[:10]
    # Target 0's index is kept for the resumed delivery; the half-built one of target 1 goes.
    assert cleanups == [f"eval-{run_hex}-2"]
    statuses = [
        (r.target_index, r.status)
        for r in (await env.session.execute(select(EvaluationRunItem))).scalars()
    ]
    assert sorted(statuses) == [(0, "scored"), (0, "scored"), (1, "pending"), (1, "pending")]
    # The retried delivery does not prepare target 0 again and finishes the run.
    prepared: list[int] = []
    cleanups.clear()

    async def prepare(*, evaluation_run_id: UUID, target_index: int, **_: Any) -> Any:
        prepared.append(target_index)
        version = evaluation_tasks._build_target_index_version(
            evaluation_run_id=evaluation_run_id, target_index=target_index
        )
        return version, evaluation_tasks.ChunkingCorpusStats(1, 1.0, 0.0, 1, 1, {}, {}, {})

    monkeypatch.setattr(evaluation_tasks, "_prepare_chunking_target_corpus_async", prepare)
    result = await _drive(run_id)
    assert result["status"] == "completed"
    assert prepared == [1]
    assert cleanups == [f"eval-{run_hex}-1", f"eval-{run_hex}-2"]
    assert org_id is not None


@pytest.mark.asyncio
async def test_a_spent_slice_does_not_prepare_the_next_target(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    env, run_id, _ = await _two_target_env(db_session, monkeypatch)
    cleanups = _wire_corpus(monkeypatch)
    # limit, two loop checks of target 0, then the time is spent.
    ticks = iter([0.0, 0.0, 0.0] + [10_000.0] * 50)
    monkeypatch.setattr("app.workers.evaluation.engine.work.monotonic", lambda: next(ticks))
    result = await _drive(run_id)
    assert result["continued"] is True
    assert cleanups == []  # the index of target 0 waits for the next slice
    rows = [
        (r.target_index, r.status)
        for r in (await env.session.execute(select(EvaluationRunItem))).scalars()
    ]
    assert (1, "pending") in rows


@pytest.mark.asyncio
async def test_cleanup_failure_is_recorded_not_raised(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    env, run_id, _ = await _two_target_env(db_session, monkeypatch)
    _wire_corpus(monkeypatch)

    async def broken(**_: Any) -> EvalIndexCleanupResult:
        raise RuntimeError("qdrant down")

    monkeypatch.setattr(evaluation_tasks, "cleanup_eval_index_version_async", broken)
    result = await _drive(run_id)
    assert result["status"] == "completed"
    assert {e["error"] for e in result["metrics_summary"]["eval_index_cleanup"]} == {"RuntimeError"}
    assert env.cleanups == []


@pytest.mark.asyncio
async def test_terminal_failure_fails_a_v2_run_and_skips_pending_items(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    env, run_id, _ = await _two_target_env(db_session, monkeypatch)
    cleanups = _wire_corpus(monkeypatch, fail_on_target=1)
    with pytest.raises(RuntimeError):
        await _drive(run_id)
    assert await mark_terminal_failure(run_id) is True
    run_hex = UUID(run_id).hex[:10]
    assert cleanups == [f"eval-{run_hex}-2", f"eval-{run_hex}-1"]
    run = (
        await env.session.execute(select(EvaluationRun).where(EvaluationRun.id == UUID(run_id)))
    ).scalar_one()
    await env.session.refresh(run)
    assert (run.status, run.outcome, run.error_code) == ("failed", "failed", "run_failed")
    states = {r.status for r in (await env.session.execute(select(EvaluationRunItem))).scalars()}
    assert states == {"scored", "skipped"}


@pytest.mark.asyncio
async def test_terminal_failure_ignores_other_engines_and_missing_runs(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    run_id, _, doc_id, chunk_id = await seed(db_session, ["q1"])
    make_env(db_session, monkeypatch, document_id=doc_id, chunk_id=chunk_id)
    assert await mark_terminal_failure(run_id) is False
    from uuid import uuid4

    assert await mark_terminal_failure(str(uuid4())) is False


@pytest.mark.asyncio
async def test_drive_rejects_bad_ids_and_missing_runs(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.workers.base_task import PermanentTaskError

    _run_id, _, doc_id, chunk_id = await seed(db_session, ["q1"])
    make_env(db_session, monkeypatch, document_id=doc_id, chunk_id=chunk_id)
    with pytest.raises(PermanentTaskError, match="Invalid"):
        await _drive("not-a-uuid")
    with pytest.raises(PermanentTaskError, match="not found"):
        await _drive(str(UUID(int=7)))
    assert settings.evaluation_max_error_rate == 0.5
