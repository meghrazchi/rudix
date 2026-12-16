"""Metric report on engine v2 (R18-05): stored with items, rebuilt from them, old keys kept."""

from __future__ import annotations

from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.domains.evaluations.repositories.run_items import RunItemRepository
from app.models.document import Document
from app.models.evaluation import EvaluationQuestion, EvaluationResult, EvaluationRun
from app.workers import evaluation_tasks
from app.workers.evaluation.engine.entry import drive
from app.workers.evaluation.engine.metric_report import (
    item_record,
    stats_config,
    target_report,
    target_report_async,
)
from tests.evaluation_engine_support import Env, make_env, seed
from tests.test_evaluation_worker import _fake_rerank_provider  # noqa: F401

_items = RunItemRepository()
result: dict[str, Any] = {}
OLD_KEYS = (
    "question_total_count",
    "question_success_count",
    "question_failure_count",
    "retrieval_hit_rate",
    "retrieval_mrr",
    "context_precision",
    "context_recall",
    "faithfulness_score",
    "answer_relevance_score",
    "citation_accuracy_score",
    "refusal_accuracy",
    "refusal_accuracy_score",
    "latency_ms_p95",
    "cost_usd_per_question",
    "comparison_targets",
    "evaluation_pipeline",
    "run",
)


async def _rules(db: AsyncSession, run_id: str, doc_id: UUID) -> None:
    run = await db.get(EvaluationRun, UUID(run_id))
    assert run is not None
    run.config = {**run.config, "run_engine": "v2"}
    questions = (
        (
            await db.execute(
                select(EvaluationQuestion).where(
                    EvaluationQuestion.evaluation_set_id == run.evaluation_set_id
                )
            )
        )
        .scalars()
        .all()
    )
    by_text = {q.question: q for q in questions}
    first = by_text["q1"]
    first.expected_answer = "Employees receive twenty days of annual leave."
    first.expected_sources = [{"document_id": str(doc_id), "page_number": 1}]
    first.required_facts = ["twenty days"]
    first.forbidden_content = ["thirty"]
    first.weight = 2.0
    first.difficulty = "easy"
    first.question_language = "en"
    first.metadata_json = {"tags": ["leave", "hr"]}
    by_text["q2"].expected_behavior = "refuse"
    by_text["q2"].expected_answer = None
    by_text["q2"].expected_document_id = None
    by_text["q2"].expected_page_number = None
    by_text["q2"].expected_sources = None
    await db.commit()


@pytest.fixture
async def env(db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch) -> tuple[Env, str, UUID]:
    run_id, _org, doc_id, chunk_id = await seed(db_session, ["q1", "q2", "q3"])
    e = make_env(db_session, monkeypatch, document_id=doc_id, chunk_id=chunk_id)
    await _rules(db_session, run_id, doc_id)
    return e, run_id, doc_id


async def _run(env: Env, run_id: str) -> EvaluationRun:
    global result
    result = await drive(run_id, request_id=None, organization_id=None, user_id=None)
    run = await env.session.get(EvaluationRun, UUID(run_id))
    assert run is not None
    await env.session.refresh(run)
    return run


@pytest.mark.asyncio
async def test_summary_has_report_and_keeps_every_old_key(env: tuple[Env, str, UUID]) -> None:
    e, run_id, _doc = env
    run = await _run(e, run_id)
    summary = run.summary
    assert summary == run.config["metrics_summary"]
    for key in OLD_KEYS:
        assert key in summary, key
    assert summary["comparison_targets"][0]["metric_report"] == summary["metric_report"]
    report = summary["metric_report"]
    assert report["method"] == "heuristic" and report["statistics"]["seed"] == 1801
    assert report["counts"] == {"scored": 3, "errored": 0, "skipped": 0, "reference_missing": 0}
    retrieval = report["metrics"]["retrieval"]
    assert retrieval["hit_rate_at_k"]["n"] == 2 and retrieval["hit_rate_at_k"]["value"] == 1.0
    assert report["metrics"]["answer"]["correctness_required_facts"]["value"] == 1.0
    assert report["metrics"]["answer"]["forbidden_content_violation"]["value"] == 0.0
    # q2 expected a refusal but was answered: recall 0, precision undefined
    assert report["refusal"]["recall"]["value"] == 0.0
    assert report["refusal"]["precision"]["value"] is None
    assert set(report["breakdowns"]["tag"]) == {"hr", "leave"}
    assert report["breakdowns"]["difficulty"]["easy"]["questions"] == 1
    assert report["breakdowns"]["document_type"]["pdf"]["questions"] == 2
    assert report["breakdowns"]["document_type"]["unknown"]["questions"] == 1
    assert report["operations"]["latency_ms"]["total"]["n"] == 3
    stored = (
        await e.session.execute(
            select(EvaluationResult.details).where(
                EvaluationResult.evaluation_run_id == UUID(run_id)
            )
        )
    ).scalars()
    assert all(details["metrics_v2"]["method"] == "heuristic" for details in stored)
    # the task result and the audit log carry no report
    assert "metric_report" not in result["metrics_summary"]
    assert "metric_report" not in result["metrics_summary"]["comparison_targets"][0]


@pytest.mark.asyncio
async def test_report_is_rebuilt_identically_from_stored_items(
    env: tuple[Env, str, UUID],
) -> None:
    e, run_id, _doc = env
    run = await _run(e, run_id)
    rows = await _items.list_for_summary(
        e.session, organization_id=run.organization_id, run_id=run.id
    )
    questions = (
        (
            await e.session.execute(
                select(EvaluationQuestion).where(
                    EvaluationQuestion.evaluation_set_id == run.evaluation_set_id
                )
            )
        )
        .scalars()
        .all()
    )
    docs = {d.id: d for d in (await e.session.execute(select(Document))).scalars()}
    again = target_report(list(questions), frozenset(), docs, rows, trials=1)
    assert again == run.summary["metric_report"]
    assert await target_report_async(list(questions), frozenset(), docs, rows, trials=1) == again
    assert await target_report_async(list(questions), frozenset(), docs, [], trials=1) is None
    assert stats_config().seed == settings.evaluation_bootstrap_seed


@pytest.mark.asyncio
async def test_errored_items_are_counted_next_to_every_aggregate(
    env: tuple[Env, str, UUID], monkeypatch: pytest.MonkeyPatch
) -> None:
    e, run_id, _doc = env
    monkeypatch.setattr(settings, "evaluation_error_rate_min_items", 100)
    e.retrieval.script["q3"] = [ValueError("boom")]
    run = await _run(e, run_id)
    report = run.summary["metric_report"]
    assert report["counts"]["errored"] == 1 and report["counts"]["scored"] == 2
    assert report["metrics"]["retrieval"]["mrr"]["errored"] == 1
    assert report["operations"]["per_item"]["cost_usd"]["errored"] == 1


def test_target_report_without_records_is_none_and_handles_odd_rows() -> None:
    qid = uuid4()
    rows: list[Any] = [(0, qid, "scored", {"no": "record"}), (0, qid, "scored", None)]
    assert target_report([], frozenset(), {}, rows, trials=1) is None


def test_target_report_counts_skipped_and_reference_missing() -> None:
    gone, other, ghost = uuid4(), uuid4(), uuid4()
    record = {
        "retrieval": {"mrr": 1.0},
        "refusal": {"expected_refuse": False, "refused": False},
        "operations": {},
    }
    rows: list[Any] = [
        (0, gone, "skipped", None),
        (0, other, "skipped", None),
        (0, ghost, "scored", {"metrics_v2": record}),
        (0, ghost, "pending", None),
    ]
    report = target_report([], frozenset({gone}), {}, rows, trials=1)
    assert report is not None
    assert report["counts"] == {"scored": 1, "errored": 0, "skipped": 1, "reference_missing": 1}
    assert report["metrics"]["retrieval"]["mrr"]["skipped"] == 2
    assert report["breakdowns"]["tag"] == {}


@pytest.mark.asyncio
async def test_flag_off_summary_has_no_report(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    run_id, _org, doc_id, chunk_id = await seed(db_session, ["q1"])
    make_env(db_session, monkeypatch, document_id=doc_id, chunk_id=chunk_id)
    monkeypatch.setattr(settings, "feature_enable_evaluation_run_engine_v2", False)
    await evaluation_tasks._run_evaluation_async(run_id)
    run = await db_session.get(EvaluationRun, UUID(run_id))
    assert run is not None
    await db_session.refresh(run)
    assert "metric_report" not in run.config["metrics_summary"]
    details = (
        await db_session.execute(
            select(EvaluationResult.details).where(EvaluationResult.evaluation_run_id == run.id)
        )
    ).scalar_one()
    assert "metrics_v2" not in details


def test_item_record_matches_by_document_and_page_on_an_evaluation_index() -> None:
    from types import SimpleNamespace

    doc = uuid4()
    question = SimpleNamespace(
        expected_answer="x",
        expected_document_id=None,
        expected_page_number=None,
        expected_sources=[{"document_id": str(doc), "chunk_id": "stored-chunk"}],
        expected_behavior=None,
    )
    details = {
        "retrieved_chunks": [{"document_id": str(doc), "chunk_id": "eval-chunk", "page_number": 1}],
        "not_found": False,
    }
    stored = item_record(question, answer="a", details=details, latency_ms=1)
    assert stored["chunk_matching"] == "chunk_id"
    assert stored["retrieval"]["hit_rate_at_k"] == 0.0
    eval_index = item_record(
        question, answer="a", details=details, latency_ms=1, index_version="eval-run1-0"
    )
    assert eval_index["chunk_matching"] == "document_page"
    assert eval_index["retrieval"]["hit_rate_at_k"] == 1.0
