"""Estimate, per-run cost limit, metrics and alerts wiring of R18-08."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import metrics_evaluation as me
from app.core.config import settings
from app.core.tracing_redaction import is_allowed_attribute
from app.domains.evaluations.services.run_estimate import estimate_run
from app.models.evaluation import EvaluationResult, EvaluationRun, EvaluationSet
from app.workers.base_task import PermanentTaskError
from app.workers.evaluation.config import _parse_max_cost
from app.workers.evaluation.engine.stops import budget_reached

pytestmark = pytest.mark.isolation


def _value(metric: object, **labels: str) -> float:
    sample = metric.labels(**labels) if labels else metric
    return float(sample._value.get())  # type: ignore[attr-defined]


def test_run_cost_limit_takes_the_lower_of_run_and_deployment(monkeypatch) -> None:
    monkeypatch.setattr(settings, "evaluation_max_run_tokens", None)
    monkeypatch.setattr(settings, "evaluation_max_run_cost_usd", None)
    assert not budget_reached(tokens=10, cost=5.0)
    assert budget_reached(tokens=10, cost=5.0, run_max_cost=5.0)
    monkeypatch.setattr(settings, "evaluation_max_run_cost_usd", 1.0)
    assert budget_reached(tokens=10, cost=2.0, run_max_cost=5.0)
    assert not budget_reached(tokens=10, cost=0.5, run_max_cost=5.0)


def test_max_cost_is_validated() -> None:
    assert _parse_max_cost({}) is None
    assert _parse_max_cost({"max_cost_usd": 2}) == 2.0
    for bad in (0, -1, True, "3", float("inf"), float("nan")):
        with pytest.raises(PermanentTaskError):
            _parse_max_cost({"max_cost_usd": bad})


async def test_estimate_uses_history_of_this_organization_only(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        settings, "model_price_catalog", '{"openai": {"*": {"input": 1, "output": 2}}}'
    )
    org, other = uuid4(), uuid4()
    set_id = uuid4()
    session = db_session

    async def estimate(organization_id, judge=None):
        return await estimate_run(
            session,
            organization_id=organization_id,
            evaluation_set_id=set_id,
            items=10,
            answer_model=("openai", "model-a"),
            judge_model=judge,
            judge_correctness=judge is not None,
        )

    empty = await estimate(org)
    assert (empty["basis"], empty["model_calls"]) == ("heuristic", 20)
    judged = await estimate(org, ("openai", "model-b"))
    assert judged["model_calls"] == 50
    assert judged["input_tokens"] > empty["input_tokens"]
    assert judged["cost_usd_low"] <= judged["cost_usd_high"]

    session.add(EvaluationSet(id=set_id, organization_id=org, name="s"))
    run = EvaluationRun(
        id=uuid4(),
        evaluation_set_id=set_id,
        organization_id=org,
        status="completed",
        items_done=2,
        config={},
    )
    session.add(run)
    for cost in (Decimal("0.01"), Decimal("0.03")):
        session.add(
            EvaluationResult(
                evaluation_run_id=run.id,
                evaluation_question_id=uuid4(),
                organization_id=org,
                input_tokens=100,
                output_tokens=20,
                cost_usd=cost,
            )
        )
    await session.flush()
    history = await estimate(org)
    assert history["basis"] == "history" and history["sample_items"] == 2
    assert (history["input_tokens"], history["output_tokens"]) == (1000, 200)
    assert history["cost_usd_low"] == pytest.approx(0.1)
    assert history["cost_usd_high"] == pytest.approx(0.3)
    assert (await estimate(other))["basis"] == "heuristic"

    await session.execute(EvaluationResult.__table__.update().values(cost_usd=None))
    unpriced = await estimate(org)
    assert unpriced["cost_usd_low"] is None and unpriced["cost_usd_high"] is None


def test_metrics_have_bounded_labels(monkeypatch) -> None:
    monkeypatch.setattr(me, "is_metrics_enabled", lambda: True)
    before = _value(me.JUDGE_ERRORS_TOTAL, code="other")
    scored = _value(me.ITEMS_TOTAL, status="scored")
    me.record_item(
        "scored",
        seconds=1.0,
        input_tokens=3,
        output_tokens=2,
        cost_usd=0.5,
        judge_error="something new",
    )
    me.record_item("weird", seconds=-1.0, judge_error="judge_invalid_output")
    me.record_run_final("passed")
    me.record_run_final("nonsense")
    me.record_recovery("requeued")
    me.record_recovery("nonsense")
    me.record_item("skipped", seconds=0.0)
    for tz in (UTC, None):
        me.record_queue_wait(datetime.now(tz))
    assert _value(me.ITEMS_TOTAL, status="scored") == scored + 1
    assert _value(me.JUDGE_ERRORS_TOTAL, code="other") == before + 1


def test_disabled_metrics_record_nothing(monkeypatch) -> None:
    monkeypatch.setattr(me, "is_metrics_enabled", lambda: False)
    scored = _value(me.ITEMS_TOTAL, status="scored")
    me.record_item("scored", seconds=1.0)
    me.record_run_final("passed")
    me.record_recovery("failed")
    me.record_queue_wait(datetime.now(UTC))
    assert _value(me.ITEMS_TOTAL, status="scored") == scored


def test_item_span_ids_pass_redaction() -> None:
    assert is_allowed_attribute("rudix.evaluation.run_id")
    assert is_allowed_attribute("rudix.evaluation.item_id")
