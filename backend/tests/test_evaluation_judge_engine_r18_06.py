"""The judge on engine v2, reviews, calibration and cache retention (R18-06)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import settings
from app.domains.evaluations.services import calibration
from app.domains.evaluations.services.calibration_requests import request_calibration
from app.domains.evaluations.services.item_review import (
    ReviewConflictError,
    ReviewInvalidError,
    ReviewNotFoundError,
    record_review,
)
from app.interfaces.http.quality_gates import _judge_calibration
from app.models.evaluation import EvaluationResult
from app.models.evaluation_judge import EvaluationJudgeCache
from app.models.usage import UsageEvent
from app.workers import evaluation_tasks
from app.workers.evaluation.engine.retention import prune_judge_cache
from tests.evaluation_judge_support import ScriptedJudge, reply
from tests.evaluation_pinned_support import _items, _run, _setup, _start

METRICS = {"faithfulness": True, "correctness": True, "answer_relevance": True}


def _factory(session: AsyncSession) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(bind=session.bind, class_=AsyncSession, expire_on_commit=False)


async def _usage(session: AsyncSession, org: UUID) -> list[UsageEvent]:
    rows = await session.execute(select(UsageEvent).where(UsageEvent.organization_id == org))
    return list(rows.scalars().all())


async def _results(session: AsyncSession, run_id: str) -> list[EvaluationResult]:
    rows = await session.execute(
        select(EvaluationResult)
        .where(EvaluationResult.evaluation_run_id == UUID(run_id))
        .execution_options(populate_existing=True)
    )
    return list(rows.scalars().all())


async def _judged_run(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch, judge: ScriptedJudge
) -> tuple[str, UUID]:
    _, run_id, org_id, _ = await _setup(db_session, monkeypatch, config={"metric_options": METRICS})
    monkeypatch.setattr(evaluation_tasks, "default_provider_factory", judge)
    assert (await _start(run_id))["status"] == "completed"
    return run_id, org_id


@pytest.mark.asyncio
async def test_judged_run_stores_verdicts_usage_cache_and_summary(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    judge = ScriptedJudge(lambda request: reply(0.5, [True, False]))
    run_id, org_id = await _judged_run(db_session, monkeypatch, judge)
    results = await _results(db_session, run_id)
    assert len(results) == 3 and len(judge.requests) == 9
    for row in results:
        assert row.faithfulness_score == 0.5 and row.judge_prompt_version == "judge-1"
        assert row.details["score_source"]["faithfulness_score"] == "judge"
        assert row.details["heuristic_scores"]["faithfulness_score"] is not None
        assert row.details["judge"]["metrics"]["correctness"]["claims"][1]["supported"] is False
        assert row.input_tokens >= 300

    run = await _run(db_session, run_id)
    block = run.config["metrics_summary"]["judge"]
    assert block["items_judged"] == 3 and block["items_with_judge_error"] == 0
    assert block["calibration"]["verified"] is False
    report = run.config["metrics_summary"]["metric_report"]
    assert report["metrics"]["judge"]["faithfulness"]["value"] == 0.5
    assert report["metrics"]["judge"]["faithfulness"]["method"] == "judge"
    assert report["metrics"]["answer"]["faithfulness"]["method"] == "heuristic"
    assert run.total_input_tokens >= 900

    events = await _usage(db_session, org_id)
    judge_events = [e for e in events if e.task_type == "evaluation_judge"]
    assert sum(e.metadata_json["calls"] for e in judge_events) == 9
    assert {e.metadata_json["evaluation_run_id"] for e in judge_events} == {run_id}
    cache = (await db_session.execute(select(EvaluationJudgeCache))).scalars().all()
    assert cache and {row.organization_id for row in cache} == {org_id}

    # A duplicate delivery of a finished run calls nothing and books nothing.
    assert (await _start(run_id))["status"] == "skipped"
    assert len(judge.requests) == 9 and len(await _usage(db_session, org_id)) == len(events)


@pytest.mark.asyncio
async def test_judge_failure_is_recorded_and_the_item_stays_scored(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    run_id, _ = await _judged_run(db_session, monkeypatch, ScriptedJudge(lambda request: "junk"))
    rows = await _results(db_session, run_id)
    assert {row.judge_error_code for row in rows} == {"judge_invalid_output"}
    assert {row.faithfulness_score for row in rows} == {None}
    assert {item.status for item in await _items(db_session, run_id)} == {"scored"}
    run = await _run(db_session, run_id)
    assert run.config["metrics_summary"]["judge"]["items_with_judge_error"] == 3


@pytest.mark.asyncio
@pytest.mark.isolation
async def test_review_is_stored_beside_the_judge_score_and_is_tenant_scoped(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    run_id, org_id = await _judged_run(db_session, monkeypatch, ScriptedJudge())
    item = (await _items(db_session, run_id))[0]
    args: dict[str, Any] = {
        "run_id": UUID(run_id),
        "item_id": item.id,
        "metric": "faithfulness",
        "score": 0.0,
        "reason": "the second sentence is invented",
        "reviewer_id": None,
    }
    with pytest.raises(ReviewNotFoundError):
        await record_review(db_session, organization_id=uuid4(), **args)
    with pytest.raises(ReviewNotFoundError):
        await record_review(db_session, organization_id=org_id, **{**args, "item_id": uuid4()})
    for bad in ({"metric": "x"}, {"score": 2.0}, {"reason": " "}):
        with pytest.raises(ReviewInvalidError):
            await record_review(db_session, organization_id=org_id, **{**args, **bad})

    review = await record_review(db_session, organization_id=org_id, **args)
    await db_session.commit()
    assert (review.judge_score, review.override_score) == (1.0, 0.0)
    review = await record_review(db_session, organization_id=org_id, **{**args, "score": 0.5})
    await db_session.commit()
    assert (review.judge_score, review.override_score) == (1.0, 0.5)

    assert {row.faithfulness_score for row in await _results(db_session, run_id)} == {1.0}
    run = await _run(db_session, run_id)
    summary = run.config["metrics_summary"]
    assert summary["faithfulness_score"] == 1.0
    reviewed = summary["reviewed_metrics"][0]["metrics"]["faithfulness"]
    assert reviewed["overrides"] == 1 and reviewed["value"] == pytest.approx(0.8333, abs=1e-4)
    assert reviewed["ci"] is not None and run.summary["reviewed_metrics"]


@pytest.mark.asyncio
async def test_an_open_run_cannot_be_reviewed(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, run_id, org_id, _ = await _setup(db_session, monkeypatch)
    with pytest.raises(ReviewConflictError):
        await record_review(
            db_session,
            organization_id=org_id,
            run_id=UUID(run_id),
            item_id=uuid4(),
            metric="faithfulness",
            score=1.0,
            reason="r",
            reviewer_id=None,
        )


@pytest.mark.asyncio
@pytest.mark.isolation
async def test_calibration_set_agreement_and_usage_once(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, _, org_id, _ = await _setup(db_session, monkeypatch)
    queued: list[tuple[Any, ...]] = []

    def enqueue(*args: Any, **kwargs: Any) -> None:
        queued.append(args)

    with pytest.raises(calibration.CalibrationError):
        await request_calibration(db_session, organization_id=org_id, user_id=None, enqueue=enqueue)
    for bad in (
        {"human_scores": {}},
        {"human_scores": {"x": 1}},
        {"human_scores": {"relevance": 3}},
        {"question": " "},
        {"answer": "a" * 9000},
        {"context": ["c"] * 50},
    ):
        with pytest.raises(calibration.CalibrationError):
            await calibration.add_example(
                db_session,
                organization_id=org_id,
                created_by_id=None,
                **{"question": "q", "answer": "a", "human_scores": {"relevance": 1}, **bad},
            )
    examples = [
        await calibration.add_example(
            db_session,
            organization_id=org_id,
            created_by_id=None,
            question=f"question {index}",
            answer="an answer",
            expected_answer="an answer",
            context=["a passage"],
            human_scores={"relevance": human, "faithfulness": human},
        )
        for index, human in enumerate([1, 1, 0])
    ]
    await db_session.commit()
    assert await calibration.list_examples(db_session, organization_id=uuid4()) == []
    assert not await calibration.delete_example(
        db_session, organization_id=uuid4(), example_id=examples[0].id
    )
    page = await calibration.list_examples(db_session, organization_id=org_id, limit=2)
    rest = await calibration.list_examples(db_session, organization_id=org_id, after_id=page[-1].id)
    assert len(page) == 2 and len(rest) == 1
    await request_calibration(db_session, organization_id=org_id, user_id=None, enqueue=enqueue)
    assert queued and queued[0][0] == str(org_id)

    monkeypatch.setattr(settings, "evaluation_judge_max_concurrency", 2)
    judge = ScriptedJudge()
    for _ in range(2):
        await calibration.run_calibration(
            org_id, session_factory=_factory(db_session), provider_factory=judge
        )
    assert len(judge.requests) == 6
    events = [e for e in await _usage(db_session, org_id) if e.task_type == "evaluation_judge"]
    assert sum(e.metadata_json["calls"] for e in events) == 6
    config = await calibration.current_judge(db_session, org_id)
    status = await calibration.calibration_status(
        db_session, organization_id=org_id, config_digest=config.digest
    )
    # Three labels are too few to have calibrated anything.
    assert not status["verified"] and not calibration.meets_agreement(status, 0.6)
    monkeypatch.setattr(settings, "evaluation_judge_min_calibration_examples", 3)
    status = await calibration.calibration_status(
        db_session, organization_id=org_id, config_digest=config.digest
    )
    assert status["verified"] and not status["stale"]
    assert status["metrics"]["relevance"]["agreement_rate"] == pytest.approx(0.6667)
    assert calibration.meets_agreement(status, 0.6)
    assert not calibration.meets_agreement(status, 0.9)

    assert await calibration.delete_example(
        db_session, organization_id=org_id, example_id=examples[0].id
    )
    await db_session.commit()
    stale = await calibration.calibration_status(
        db_session, organization_id=org_id, config_digest=config.digest
    )
    assert stale["stale"] and not calibration.meets_agreement(stale, 0.1)
    # A gate reads the labels as they are now, not as the run saw them when it finished.
    finished = {"config_digest": config.digest, "calibration": status}
    at_gate_time = await _judge_calibration(
        db_session, org_id, {"metrics_summary": {"judge": finished}}
    )
    assert at_gate_time is not None and at_gate_time["stale"]
    other = await calibration.calibration_status(
        db_session, organization_id=uuid4(), config_digest=config.digest
    )
    assert other["verified"] is False

    monkeypatch.setattr(settings, "evaluation_calibration_max_examples", 1)
    with pytest.raises(calibration.CalibrationError):
        await calibration.add_example(
            db_session,
            organization_id=org_id,
            created_by_id=None,
            question="q",
            answer="a",
            human_scores={"relevance": 1},
        )

    monkeypatch.setattr(evaluation_tasks, "default_provider_factory", judge)
    later = datetime.now(UTC) + timedelta(days=365)
    assert await prune_judge_cache(db_session, now=datetime.now(UTC) - timedelta(days=1)) == 0
    assert await prune_judge_cache(db_session, now=later) > 0
