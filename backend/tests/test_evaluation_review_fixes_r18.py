"""Regressions for the second review of 1.8.0: judge override, unpriced models, reviews,
first-write races and the gate's paired comparison."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.evaluations.run_options import resolve_run_options
from app.core.config import settings
from app.core.settings.worker_platform import DEFAULT_TASK_TIME_LIMITS
from app.domains.ai.pricing import is_priced
from app.domains.evaluations.comparison.stats import StatsConfig, paired_difference
from app.domains.evaluations.judge import METRIC_CORRECTNESS
from app.domains.evaluations.judge import config as judge_config
from app.domains.evaluations.judge.config import JudgeConfig, resolve_judge_config
from app.domains.evaluations.judge.rubrics import RUBRICS, JudgeInput, JudgeOutput, score_of
from app.domains.evaluations.judge.service import cache_digest
from app.domains.evaluations.repositories.judge import JudgeRepository
from app.domains.evaluations.schemas.evaluations import EvaluationRunConfig
from app.domains.evaluations.services import item_review, run_comparison
from app.domains.evaluations.services.run_estimate import estimate_run
from app.domains.evaluations.services.schedule_times import ScheduleTimeError, next_run_after
from app.domains.quality_gates.schemas.quality_gates import QualityGateThresholds
from app.domains.quality_gates.services.quality_gate_service import evaluate_regression
from app.interfaces.http.evaluation_access import run_state_fields, target_progress
from app.interfaces.http.quality_gates import _paired_metrics
from app.models.evaluation import EvaluationRunItem
from tests.evaluation_pinned_support import _publish, _run, _setup, _start


@pytest.mark.asyncio
async def test_the_judge_model_of_a_run_is_honoured(db_session: AsyncSession) -> None:
    config = await resolve_judge_config(
        db_session,
        organization_id=uuid4(),
        evaluation_profile=None,
        run_model="run-judge-model",
    )
    assert config.model == "run-judge-model" and config.blocked_code is None


@pytest.mark.asyncio
async def test_a_cost_limit_is_refused_for_a_model_without_a_price(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "feature_enable_evaluation_run_engine_v2", True)
    monkeypatch.setattr(settings, "model_price_catalog", "")
    monkeypatch.setattr(settings, "openai_llm_input_cost_per_million_tokens_usd", 0.0)
    monkeypatch.setattr(settings, "openai_llm_output_cost_per_million_tokens_usd", 0.0)
    assert not is_priced("openai", "unknown-model")
    estimate = await estimate_run(
        db_session,
        organization_id=uuid4(),
        evaluation_set_id=uuid4(),
        items=10,
        answer_model=("openai", "unknown-model"),
    )
    assert estimate["unpriced"] is True
    assert estimate["cost_usd_low"] is None and estimate["cost_usd_high"] is None

    async def resolve() -> Any:
        return await resolve_run_options(
            db_session,
            organization_id=uuid4(),
            evaluation_set=SimpleNamespace(id=uuid4(), scope_json=None),  # type: ignore[arg-type]
            config=EvaluationRunConfig(max_cost_usd=1.0),
            dry_run=False,
        )

    with pytest.raises(HTTPException) as refused:
        await resolve()
    assert "cost_limit_unpriced_model" in str(refused.value.detail)
    monkeypatch.setattr(settings, "evaluation_max_run_tokens", 1000)
    assert (await resolve()).config_patch["max_cost_usd"] == 1.0
    monkeypatch.setattr(settings, "evaluation_max_run_tokens", None)
    # An explicit zero price is a real price: the model is free.
    monkeypatch.setattr(
        settings, "model_price_catalog", '{"openai": {"*": {"input": 0, "output": 0}}}'
    )
    assert is_priced("openai", "unknown-model")


def test_unlisted_required_facts_count_as_unsupported() -> None:
    output = JudgeOutput(claims=[{"claim": "one", "supported": True}], score=1.0)
    rubric = RUBRICS[METRIC_CORRECTNESS]
    assert score_of(rubric, output, expected_claims=3) == 0.3333
    assert score_of(rubric, output) == 1.0


def test_the_cache_key_changes_with_the_prompt_version() -> None:
    config = JudgeConfig(provider="openai", model="m")
    data = JudgeInput(question="q", answer="a")
    organization_id = uuid4()
    assert cache_digest(organization_id, config, METRIC_CORRECTNESS, data) != cache_digest(
        organization_id, replace(config, prompt_version="next"), METRIC_CORRECTNESS, data
    )


def test_calibration_has_a_task_time_limit() -> None:
    assert "evaluations.judge.calibrate" in DEFAULT_TASK_TIME_LIMITS


def _miss_once(monkeypatch: pytest.MonkeyPatch, repo: Any, name: str) -> None:
    """The first read sees no row, as when another writer inserts just after it."""
    real = getattr(repo, name)
    calls: list[int] = []

    async def read(*args: Any, **kwargs: Any) -> Any:
        calls.append(1)
        return None if len(calls) == 1 else await real(*args, **kwargs)

    monkeypatch.setattr(repo, name, read)


@pytest.mark.asyncio
async def test_racing_first_writes_of_a_calibration_and_a_pin(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, first, org_id, _ = await _setup(db_session, monkeypatch, config={"metric_options": {}})
    repo = JudgeRepository()
    values: dict[str, Any] = {
        "organization_id": org_id,
        "config_digest": "d" * 64,
        "judge_provider": "openai",
        "judge_model": "m",
        "prompt_version": "judge-1",
        "agreement": {},
    }
    await repo.save_calibration(db_session, example_count=1, **values)
    await db_session.commit()
    _miss_once(monkeypatch, repo, "get_calibration")
    await repo.save_calibration(db_session, example_count=2, **values)
    await db_session.commit()
    stored = await repo.get_calibration(db_session, organization_id=org_id, config_digest="d" * 64)
    assert stored is not None and stored.example_count == 2

    await _publish(db_session, await _run(db_session, first), org_id)
    await _start(first)
    pin: dict[str, Any] = {
        "organization_id": org_id,
        "evaluation_set_id": (await _run(db_session, first)).evaluation_set_id,
        "run_id": UUID(first),
        "user_id": None,
    }
    await run_comparison.pin_reference_run(db_session, **pin)
    await db_session.commit()
    _miss_once(monkeypatch, run_comparison._repo, "get_reference")
    row = await run_comparison.pin_reference_run(db_session, **pin)
    await db_session.commit()
    assert row is not None and row.run_id == UUID(first)


@pytest.mark.asyncio
async def test_a_review_during_the_aggregation_is_not_lost(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, first, org_id, _ = await _setup(db_session, monkeypatch, config={"metric_options": {}})
    await _publish(db_session, await _run(db_session, first), org_id)
    await _start(first)
    real = item_review.reviewed_metrics
    computed: list[list[dict[str, Any]]] = []
    item = await db_session.scalar(
        select(EvaluationRunItem.id).where(EvaluationRunItem.evaluation_run_id == UUID(first))
    )

    async def interrupted(session: AsyncSession, **kwargs: Any) -> list[dict[str, Any]]:
        result = await real(session, **kwargs)
        computed.append(result)
        if len(computed) == 1:
            await item_review._repo.upsert_review(
                session,
                organization_id=org_id,
                run_id=UUID(first),
                item_id=item,
                metric="relevance",
                judge_score=None,
                override_score=1.0,
                reason="late",
                reviewer_id=None,
            )
            await session.commit()
        return result

    monkeypatch.setattr(item_review, "reviewed_metrics", interrupted)
    await item_review.refresh_reviewed_metrics(
        db_session, organization_id=org_id, run_id=UUID(first)
    )
    assert len(computed) == 2
    run = await _run(db_session, first)
    await db_session.refresh(run)
    stored = run.config["metrics_summary"]["reviewed_metrics"]
    assert stored[0]["metrics"]["relevance"]["overrides"] == 1


def test_the_gate_reports_the_paired_result_but_the_means_decide() -> None:
    limits = QualityGateThresholds(regression_delta_max=0.05)
    baseline = {"retrieval_hit_rate": 0.9}

    def check(current: float, block: dict[str, Any] | None) -> tuple[bool, Any]:
        paired = None if block is None else {"retrieval.hit_rate_at_k": block}
        failed, deltas = evaluate_regression(
            limits, {"retrieval_hit_rate": current}, baseline, paired
        )
        return bool(failed), deltas[0]

    # What the comparison really returns for twelve pairs with five drops.
    unsure = paired_difference(
        [1.0] * 12,
        [0.0] * 5 + [1.0] * 7,
        [1.0] * 12,
        config=StatsConfig(),
        tolerance=0.05,
        permutations=2000,
        key="gate",
    )
    failed, delta = check(0.6, unsure)
    assert failed and delta.paired_p_value == unsure["p_value"]
    assert delta.paired_ci is not None
    assert (delta.paired_ci.low, delta.paired_ci.high) == (
        unsure["ci"]["low"],
        unsure["ci"]["high"],
    )
    # A significant paired test does not fail a drop inside the allowed delta either.
    assert not check(0.88, {**unsure, "regression": True})[0]
    for block in (None, {"insufficient_data": True}, {"not_comparable_reason": "judge"}):
        failed, delta = check(0.6, block)
        assert failed and delta.paired_p_value is None and delta.paired_ci is None


@pytest.mark.asyncio
@pytest.mark.isolation
async def test_the_gate_pairs_only_engine_v2_runs_of_one_dataset_version(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, first, org_id, _ = await _setup(db_session, monkeypatch, config={"metric_options": {}})
    await _publish(db_session, await _run(db_session, first), org_id)
    await _start(first)
    run = await _run(db_session, first)
    await db_session.refresh(run)
    pair: dict[str, Any] = {"candidate": run, "baseline": run, "tolerance": 0.05}
    metrics = await _paired_metrics(db_session, organization_id=org_id, **pair)
    assert metrics and "refusal.accuracy" in metrics
    assert await _paired_metrics(db_session, organization_id=uuid4(), **pair) is None
    other = SimpleNamespace(id=run.id, dataset_version_id=uuid4(), config=run.config)
    assert (
        await _paired_metrics(db_session, organization_id=org_id, **{**pair, "baseline": other})
        is None
    )


@pytest.mark.asyncio
async def test_a_run_judge_model_obeys_the_provider_policy_and_the_chat_price(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    def forbid(provider: str, policy: Any) -> None:
        raise ValueError("not allowed")

    monkeypatch.setattr(judge_config, "check_provider_key_governance", forbid)
    config = await resolve_judge_config(
        db_session, organization_id=uuid4(), evaluation_profile=None, run_model="m"
    )
    assert config.blocked_code == "provider_not_allowed"
    monkeypatch.setattr(settings, "feature_enable_evaluation_run_engine_v2", True)
    monkeypatch.setattr(settings, "model_price_catalog", "")
    with pytest.raises(HTTPException):
        await resolve_run_options(
            db_session,
            organization_id=uuid4(),
            evaluation_set=SimpleNamespace(id=uuid4(), scope_json=None),  # type: ignore[arg-type]
            config=EvaluationRunConfig(
                max_cost_usd=1.0,
                executor="chat_pipeline",
                metric_options={"faithfulness": True},
            ),
            dry_run=False,
        )


@pytest.mark.asyncio
async def test_other_integrity_errors_are_not_swallowed(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = JudgeRepository()
    values: dict[str, Any] = {
        "organization_id": uuid4(),
        "config_digest": "e" * 64,
        "judge_provider": "openai",
        "judge_model": "m",
        "prompt_version": "judge-1",
        "example_count": 1,
        "agreement": {},
    }
    await repo.save_calibration(db_session, **values)

    async def nothing(*args: Any, **kwargs: Any) -> None:
        return None

    monkeypatch.setattr(repo, "get_calibration", nothing)
    with pytest.raises(IntegrityError):
        await repo.save_calibration(db_session, **values)
    await db_session.rollback()

    _, first, org_id, _ = await _setup(db_session, monkeypatch, config={"metric_options": {}})
    await _publish(db_session, await _run(db_session, first), org_id)
    await _start(first)
    pin: dict[str, Any] = {
        "organization_id": org_id,
        "evaluation_set_id": (await _run(db_session, first)).evaluation_set_id,
        "run_id": UUID(first),
        "user_id": None,
    }
    await run_comparison.pin_reference_run(db_session, **pin)
    await db_session.commit()
    # Pinning again updates the one row.
    again = await run_comparison.pin_reference_run(db_session, **pin)
    await db_session.commit()
    assert again is not None and again.run_id == UUID(first)
    monkeypatch.setattr(run_comparison._repo, "get_reference", nothing)
    with pytest.raises(IntegrityError):
        await run_comparison.pin_reference_run(db_session, **pin)


@pytest.mark.asyncio
async def test_reviews_that_keep_arriving_still_settle_under_the_lock(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, first, org_id, _ = await _setup(db_session, monkeypatch, config={"metric_options": {}})
    await _publish(db_session, await _run(db_session, first), org_id)
    await _start(first)
    seen: list[int] = []

    async def changing(*args: Any, **kwargs: Any) -> dict[tuple[UUID, str], float]:
        seen.append(1)
        return {(uuid4(), "relevance"): 1.0}

    monkeypatch.setattr(item_review, "_overrides", changing)
    await item_review.refresh_reviewed_metrics(
        db_session, organization_id=org_id, run_id=UUID(first)
    )
    # Three reads per attempt, two in the last one, which holds the lock and settles.
    assert len(seen) == 3 * item_review.REFRESH_ATTEMPTS - 1
    # A run that is gone is left alone.
    await item_review.refresh_reviewed_metrics(db_session, organization_id=org_id, run_id=uuid4())


def test_a_cron_that_never_fires_is_an_error() -> None:
    with pytest.raises(ScheduleTimeError):
        # 29 February on a Monday: the next one is in 2044, past the search horizon.
        next_run_after("0 0 29 2 1", "UTC", datetime(2026, 1, 1, tzinfo=UTC))


@pytest.mark.asyncio
async def test_a_cost_limit_that_cannot_trigger_is_recorded_and_progress_is_per_target(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "model_price_catalog", "")
    monkeypatch.setattr(settings, "openai_llm_input_cost_per_million_tokens_usd", 0.0)
    monkeypatch.setattr(settings, "openai_llm_output_cost_per_million_tokens_usd", 0.0)
    monkeypatch.setattr(settings, "evaluation_max_run_cost_usd", 5.0)
    _, first, org_id, _ = await _setup(db_session, monkeypatch, config={"metric_options": {}})
    await _publish(db_session, await _run(db_session, first), org_id)
    await _start(first)
    run = await _run(db_session, first)
    await db_session.refresh(run)
    totals = run_state_fields(run)["totals"]
    assert totals.cost_limit_enforced is False  # type: ignore[attr-defined]
    targets = await target_progress(db_session, organization_id=org_id, run_id=run.id)
    assert [(t.target_index, t.items_total, t.items_done, t.items_errored) for t in targets] == [
        (0, run.items_total, run.items_done, 0)
    ]
    assert await target_progress(db_session, organization_id=uuid4(), run_id=run.id) == []
