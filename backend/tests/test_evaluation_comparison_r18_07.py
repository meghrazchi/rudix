"""Paired comparison, reference runs and gate usability rules (R18-07)."""

from __future__ import annotations

from dataclasses import replace
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.domains.evaluations.comparison.report import (
    CompareOptions,
    QuestionData,
    RunData,
    build_comparison,
    changed_questions,
    passed,
)
from app.domains.evaluations.comparison.stats import paired_difference, sign_flip_p_value
from app.domains.evaluations.metrics.bootstrap import StatsConfig
from app.domains.evaluations.services.run_comparison import (
    ComparisonInvalidError,
    ComparisonNotFoundError,
    changed_items,
    compare_runs,
    pin_reference_run,
)
from app.domains.quality_gates.schemas.quality_gates import QualityGateThresholds
from app.domains.quality_gates.services import dataset_rules
from app.domains.quality_gates.services.dataset_rules import gate_refusal_reason
from app.workers import evaluation_tasks
from tests.evaluation_pinned_support import _publish, _repo, _run, _setup, _start
from tests.test_evaluation_worker import FakeLLMService

STATS = StatsConfig(resamples=200)
OPTIONS = CompareOptions(stats=STATS, tolerance=0.02, permutations=500)


def _diff(before: list[float], after: list[float], **extra: Any) -> dict[str, Any]:
    return paired_difference(
        before,
        after,
        [1.0] * len(before),
        config=STATS,
        tolerance=0.02,
        permutations=500,
        key="k",
        **extra,
    )


def test_sign_flip_test_picks_the_method_by_size() -> None:
    args: dict[str, Any] = {"permutations": 500, "max_work": 10_000_000, "seed": "s"}
    assert sign_flip_p_value([0.0, 0.0], **args) == (1.0, "sign_flip_exact")
    p, test = sign_flip_p_value([1.0] * 5, **args)
    assert (p, test) == (2 / 32, "sign_flip_exact")
    p, test = sign_flip_p_value([1.0] * 40, **args)
    assert test == "sign_flip_monte_carlo" and p < 0.01
    p, test = sign_flip_p_value([1.0, -1.0] * 600, **args)
    assert test == "sign_flip_normal_approximation" and p == 1.0


def test_regression_needs_an_interval_without_zero_and_more_than_the_tolerance() -> None:
    drop = _diff([1.0] * 20, [0.0] * 20)
    assert drop["regression"] and not drop["improvement"] and drop["difference"] == -1.0
    assert _diff([0.0] * 20, [1.0] * 20)["improvement"]
    assert _diff([0.0] * 20, [1.0] * 20, higher_is_better=False)["regression"]
    noise = _diff([1.0, 0.0] * 10, [0.0, 1.0] * 10)
    assert not noise["regression"] and not noise["improvement"]
    small = _diff([0.5] * 20, [0.49] * 20)
    assert not small["regression"]
    assert _diff([1.0], [0.0])["ci"] is None
    assert _diff([], [])["difference"] is None


def _record(correct: float, *, refused: bool = False, expected: bool = False) -> dict[str, Any]:
    return {
        "answer": {"correctness": correct, "forbidden_content_violation": 0.0},
        "retrieval": {"hit_rate_at_k": 1.0},
        "refusal": {"expected_refuse": expected, "refused": refused},
    }


def _data(values: list[float], *, version: UUID | None, ids: list[UUID]) -> RunData:
    return RunData(
        run_id=uuid4(),
        evaluation_set_id=uuid4(),
        dataset_version_id=version,
        fingerprint={"answer_model": f"m{values[0]}"},
        questions={
            question_id: QuestionData(question_hash="h", records=[_record(value)])
            for question_id, value in zip(ids, values, strict=True)
        },
    )


def test_comparison_pairs_the_same_questions_and_lists_differences_first() -> None:
    ids = [uuid4() for _ in range(20)]
    version = uuid4()
    before = _data([1.0] * 20, version=version, ids=ids)
    after = _data([0.0] * 20, version=version, ids=ids)
    after.questions[ids[0]].question_hash = "edited"
    after.questions[ids[1]].records = []
    after.questions[ids[1]].errored = 1
    report = build_comparison(before, after, options=OPTIONS)
    assert list(report)[2] == "fingerprint_differences"
    assert report["fingerprint_differences"][0]["field"] == "answer_model"
    assert report["items"]["paired"] == 18 and report["items"]["changed_question"] == 1
    assert "answer.correctness" in report["regressions"]
    changes = dict(changed_questions(before, after))
    assert changes[ids[1]] == "regressed" and ids[0] not in changes
    other = _data([0.0] * 20, version=uuid4(), ids=ids)
    report = build_comparison(before, other, options=OPTIONS)
    assert not report["comparable"] and report["regressions"] == []


def test_pass_rule() -> None:
    def question(record: dict[str, Any]) -> QuestionData:
        return QuestionData(question_hash="h", records=[record])

    assert passed(question(_record(1.0)))
    assert not passed(question(_record(0.0)))
    assert not passed(question(_record(1.0, refused=True)))
    violating = _record(1.0)
    violating["answer"]["forbidden_content_violation"] = 1.0
    assert not passed(question(violating))
    assert passed(question({"retrieval": {"hit_rate_at_k": 1.0}}))
    assert passed(question({}))
    assert not passed(QuestionData(question_hash="h"))


class _Refusing(FakeLLMService):
    async def generate_answer(self, **kwargs: object) -> object:
        result = await super().generate_answer(prompt="")
        result.answer, result.not_found = "", True  # type: ignore[attr-defined]
        return result


async def _second_run(db_session: AsyncSession, first: str, org_id: UUID) -> str:
    source = await _run(db_session, first)
    config = {
        key: value
        for key, value in source.config.items()
        if key not in ("engine_state", "metrics_summary")
    }
    run = await _repo.create_evaluation_run(
        db_session,
        evaluation_set_id=source.evaluation_set_id,
        status="queued",
        config=config,
    )
    await db_session.commit()
    return str(run.id)


@pytest.mark.asyncio
@pytest.mark.isolation
async def test_reference_run_comparison_and_changed_items(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "evaluation_regression_min_pairs", 2)
    questions = [f"q{index}" for index in range(6)]
    _, first, org_id, _ = await _setup(
        db_session, monkeypatch, questions=questions, config={"metric_options": {}}
    )
    await _publish(db_session, await _run(db_session, first), org_id)
    assert (await _start(first))["status"] == "completed"
    set_id = (await _run(db_session, first)).evaluation_set_id
    pin: dict[str, Any] = {"evaluation_set_id": set_id, "user_id": None}

    with pytest.raises(ComparisonInvalidError):
        await compare_runs(db_session, organization_id=org_id, run_id=UUID(first))
    with pytest.raises(ComparisonNotFoundError):
        await pin_reference_run(db_session, organization_id=uuid4(), run_id=UUID(first), **pin)
    await pin_reference_run(db_session, organization_id=org_id, run_id=UUID(first), **pin)
    await db_session.commit()

    second = await _second_run(db_session, first, org_id)
    with pytest.raises(ComparisonInvalidError):
        await pin_reference_run(db_session, organization_id=org_id, run_id=UUID(second), **pin)
    monkeypatch.setattr(evaluation_tasks, "LLMService", _Refusing)
    assert (await _start(second))["status"] == "completed"

    stored = (await _run(db_session, second)).config["metrics_summary"]["reference_comparison"]
    assert stored["reference_run_id"] == first and stored["comparable"]
    assert "refusal.accuracy" in stored["regressions"]
    assert "reference_comparison" not in (await _run(db_session, first)).config["metrics_summary"]

    live = await compare_runs(
        db_session, organization_id=org_id, run_id=UUID(second), reference_run_id=UUID(first)
    )
    assert live["regressions"] == stored["regressions"]
    for wrong in ({"organization_id": uuid4()}, {"run_id": uuid4()}):
        with pytest.raises(ComparisonNotFoundError):
            await compare_runs(
                db_session, **{"organization_id": org_id, "run_id": UUID(second), **wrong}
            )
    with pytest.raises(ComparisonNotFoundError):
        await compare_runs(
            db_session, organization_id=org_id, run_id=UUID(second), reference_run_id=uuid4()
        )

    page = await changed_items(db_session, organization_id=org_id, run_id=UUID(second), limit=4)
    rest = await changed_items(
        db_session,
        organization_id=org_id,
        run_id=UUID(second),
        limit=4,
        after_question_id=UUID(page["next_after_question_id"]),
    )
    assert len(page["items"]) == 4 and len(rest["items"]) == 2
    assert rest["next_after_question_id"] is None
    assert page["items"][0]["change"] == "regressed" and page["items"][0]["reference_answer"]

    assert await pin_reference_run(db_session, organization_id=org_id, run_id=None, **pin) is None
    await db_session.commit()
    with pytest.raises(ComparisonInvalidError):
        await compare_runs(db_session, organization_id=org_id, run_id=UUID(second))


def _config(**summary: Any) -> dict[str, Any]:
    return {"metrics_summary": summary}


def _v2(scored: int, errored: int, outcome: str = "passed", **extra: Any) -> dict[str, Any]:
    items = {"scored": scored, "errored": errored}
    return _config(run={"engine": "v2", "outcome": outcome, "items": items}, **extra)


def test_gates_refuse_unusable_runs(monkeypatch: pytest.MonkeyPatch) -> None:
    def refused(config: dict[str, Any], limits: Any = None, **kwargs: Any) -> str | None:
        kwargs.setdefault("status", "completed")
        return gate_refusal_reason(config, limits, **kwargs)

    assert refused(_v2(10, 0)) is None
    assert refused(_v2(10, 0, "cancelled")) == dataset_rules.REFUSAL_OUTCOME
    assert refused(_v2(10, 0), outcome="budget_exceeded") == dataset_rules.REFUSAL_OUTCOME
    assert refused(_v2(7, 3)) == dataset_rules.REFUSAL_ERROR_RATE
    assert refused(_v2(0, 0)) == dataset_rules.REFUSAL_TOO_FEW
    lenient = QualityGateThresholds(max_error_rate=0.5, min_scored_items=20)
    assert refused(_v2(7, 3), lenient) == dataset_rules.REFUSAL_TOO_FEW
    # Older runs keep working unless the gate sets a limit.
    old = _config(question_success_count=1, question_failure_count=9)
    assert refused(old) is None
    assert refused(old, lenient) == dataset_rules.REFUSAL_ERROR_RATE
    assert refused({}) is None
    # A run that did not finish measures nothing, whatever the gate's limits are.
    for status in ("queued", "running", "failed", "cancelling"):
        assert refused({"run_engine": "v2"}, status=status) == dataset_rules.REFUSAL_OUTCOME
        assert refused({}, lenient, status=status) == dataset_rules.REFUSAL_OUTCOME
    assert refused({"run_engine": "v2"}) == dataset_rules.REFUSAL_OUTCOME


def test_gates_on_judged_metrics_need_judged_items_and_a_calibrated_judge() -> None:
    def refused(config: dict[str, Any], limits: Any, **kwargs: Any) -> str | None:
        return gate_refusal_reason(config, limits, status="completed", **kwargs)

    faithful = QualityGateThresholds(faithfulness_score_min=0.8)
    # 99 judge errors and one score of 1.0 must not pass a faithfulness gate.
    broken = _v2(100, 0, judge={"items_judged": 100, "items_with_judge_error": 99})
    assert refused(broken, faithful) == dataset_rules.REFUSAL_ERROR_RATE
    per_metric = {"faithfulness": {"scored": 1, "errored": 99}}
    assert (
        refused(_v2(100, 0, judge={"metrics": per_metric}), faithful)
        == dataset_rules.REFUSAL_ERROR_RATE
    )
    none_judged = _v2(100, 0, judge={"metrics": {}})
    assert refused(none_judged, faithful) == dataset_rules.REFUSAL_TOO_FEW
    good = _v2(10, 0, judge={"metrics": {"faithfulness": {"scored": 10, "errored": 0}}})
    assert refused(good, faithful) is None

    both = QualityGateThresholds(faithfulness_score_min=0.8, judge_agreement_min=0.8)
    assert refused(good, both) == dataset_rules.REFUSAL_JUDGE
    calibrated = {"metrics": {"faithfulness": {"n": 10, "agreement_rate": 0.9}}}
    assert refused(good, both, calibration=calibrated) is None
    for bad in (
        {"metrics": {"faithfulness": {"n": 1, "agreement_rate": 1.0}}},
        {"metrics": {"relevance": {"n": 10, "agreement_rate": 1.0}}},
        {**calibrated, "stale": True},
        {**calibrated, "too_many_judge_errors": True},
        {"metrics": {"faithfulness": {"n": 10, "agreement_rate": 0.5}}},
        {"metrics": {}},
    ):
        assert refused(good, both, calibration=bad) == dataset_rules.REFUSAL_JUDGE


def test_few_pairs_or_no_significance_is_never_a_regression() -> None:
    def block(before: list[float], after: list[float], **options: Any) -> dict[str, Any]:
        ids = [uuid4() for _ in before]
        version = uuid4()
        report = build_comparison(
            _data(before, version=version, ids=ids),
            _data(after, version=version, ids=ids),
            options=replace(OPTIONS, **options),
        )
        return report["metrics"]["answer.correctness"]

    two = block([1.0, 1.0], [0.0, 0.0], min_pairs=10)
    assert two["insufficient_data"] and not two["regression"]
    nine = block([1.0] * 9, [0.0] * 9, min_pairs=10)
    assert nine["insufficient_data"] and not nine["regression"]
    ten = block([1.0] * 10, [0.0] * 10, min_pairs=10)
    assert ten["regression"] and not ten["insufficient_data"]
    # Five drops in ten: the interval excludes zero, the paired test does not (p = 0.0625).
    weak = block([1.0] * 10, [0.0] * 5 + [1.0] * 5, min_pairs=10)
    assert weak["ci"]["high"] < 0 and weak["p_value"] > 0.05 and not weak["regression"]


def _judged(score: float, heuristic: float, model: str) -> RunData:
    record = _record(heuristic)
    record["judge"] = {"correctness": score}
    return RunData(
        run_id=uuid4(),
        evaluation_set_id=UUID(int=1),
        dataset_version_id=UUID(int=2),
        fingerprint={"judge_model": model},
        questions={
            UUID(int=index + 10): QuestionData(question_hash="h", records=[record])
            for index in range(12)
        },
    )


def test_a_different_judge_is_never_a_regression() -> None:
    before = _judged(1.0, 1.0, "judge-a")
    after = _judged(0.0, 1.0, "judge-b")
    report = build_comparison(before, after, options=OPTIONS)
    assert report["metrics"]["judge.correctness"]["not_comparable_reason"] == "judge_differs"
    assert report["regressions"] == []
    # Pass and fail come from the heuristic both sides share, not from two judges.
    assert changed_questions(before, after) == []
    same = build_comparison(before, _judged(0.0, 1.0, "judge-a"), options=OPTIONS)
    assert same["regressions"] == ["judge.correctness"]
    # One side without a judge score: both sides are compared on the heuristic.
    unjudged = _judged(0.0, 1.0, "judge-a")
    for question in unjudged.questions.values():
        question.records[0] = {**question.records[0], "judge": {}}
    low = _judged(0.0, 1.0, "judge-a")
    assert changed_questions(unjudged, low) == []


@pytest.mark.asyncio
async def test_a_partial_run_stores_no_regression(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "evaluation_regression_min_pairs", 2)
    monkeypatch.setattr(settings, "evaluation_batch_size", 1)
    _, first, org_id, _ = await _setup(
        db_session,
        monkeypatch,
        questions=[f"q{index}" for index in range(4)],
        config={"metric_options": {}},
    )
    await _publish(db_session, await _run(db_session, first), org_id)
    assert (await _start(first))["status"] == "completed"
    set_id = (await _run(db_session, first)).evaluation_set_id
    await pin_reference_run(
        db_session,
        organization_id=org_id,
        evaluation_set_id=set_id,
        run_id=UUID(first),
        user_id=None,
    )
    await db_session.commit()
    second = await _second_run(db_session, first, org_id)
    monkeypatch.setattr(evaluation_tasks, "LLMService", _Refusing)
    monkeypatch.setattr(settings, "evaluation_max_run_tokens", 1)
    await _start(second)
    run = await _run(db_session, second)
    await db_session.refresh(run)
    assert run.outcome == "budget_exceeded"
    assert "reference_comparison" not in run.config["metrics_summary"]
