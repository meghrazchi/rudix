"""Pre-run estimate of an evaluation (1.8.0, R18-08).

``basis: history`` scales what recent results of the same dataset booked; ``basis:
heuristic`` scales the assumed sizes below. Both are estimates, not quotes: the figure is
labelled as such. The cost is ``null`` when history holds tokens but no price, and when a
model of the run has no known price (``unpriced: true``).
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.domains.ai.pricing import estimate_cost, is_priced
from app.domains.evaluations.judge import METRIC_FAITHFULNESS, METRIC_RELEVANCE
from app.models.evaluation import EvaluationResult, EvaluationRun

BASIS_HISTORY = "history"
BASIS_HEURISTIC = "heuristic"
HISTORY_RUNS = 5
HISTORY_ROWS = 200
# Assumed sizes when a dataset has no history. Assumptions, not measurements.
ASSUMED_ANSWER_INPUT_TOKENS = 3000
ASSUMED_ANSWER_OUTPUT_TOKENS = 500
ASSUMED_JUDGE_OUTPUT_TOKENS = 300
_CHARS_PER_TOKEN = 4
_LOW, _HIGH = 0.5, 2.0


async def _history(
    session: AsyncSession, *, organization_id: UUID, evaluation_set_id: UUID
) -> list[tuple[int, int, Decimal | None]]:
    """``(input, output, cost)`` of at most ``HISTORY_ROWS`` results of the latest runs."""
    runs = (
        select(EvaluationRun.id)
        .where(
            EvaluationRun.evaluation_set_id == evaluation_set_id,
            EvaluationRun.organization_id == organization_id,
            EvaluationRun.items_done > 0,
        )
        .order_by(EvaluationRun.created_at.desc())
        .limit(HISTORY_RUNS)
    )
    run_ids = list((await session.execute(runs)).scalars())
    if not run_ids:
        return []
    rows = await session.execute(
        select(
            EvaluationResult.input_tokens,
            EvaluationResult.output_tokens,
            EvaluationResult.cost_usd,
        )
        .where(
            EvaluationResult.evaluation_run_id.in_(run_ids),
            EvaluationResult.organization_id == organization_id,
            EvaluationResult.input_tokens > 0,
        )
        .limit(HISTORY_ROWS)
    )
    return [(int(i or 0), int(o or 0), c) for i, o, c in rows.all()]


def _money(value: float) -> float:
    return round(value, 6)


async def estimate_run(
    session: AsyncSession,
    *,
    organization_id: UUID,
    evaluation_set_id: UUID,
    items: int,
    answer_model: tuple[str, str],
    judge_model: tuple[str, str] | None = None,
    judge_correctness: bool = False,
) -> dict[str, Any]:
    """Items, model calls, tokens and a cost range for a run of ``items`` items."""
    judged = 0
    if judge_model is not None:
        judged = len((METRIC_FAITHFULNESS, METRIC_RELEVANCE)) + int(judge_correctness)
    unpriced = not all(is_priced(*model) for model in (answer_model, judge_model) if model)
    out: dict[str, Any] = {
        "unpriced": unpriced,
        "estimate": True,
        "items": items,
        # One query embedding and one answer per item, plus one call per judged metric.
        "model_calls": items * (2 + judged),
    }
    rows = await _history(
        session, organization_id=organization_id, evaluation_set_id=evaluation_set_id
    )
    if rows:
        totals = sorted((i + o, i, o) for i, o, _c in rows)
        costs = sorted(float(c) for _i, _o, c in rows if c is not None and not unpriced)
        count = len(totals)
        out.update(
            basis=BASIS_HISTORY,
            sample_items=count,
            input_tokens=round(sum(i for _t, i, _o in totals) / count * items),
            output_tokens=round(sum(o for _t, _i, o in totals) / count * items),
            # 10th and 90th percentile of one item, scaled to the run.
            cost_usd_low=_money(costs[len(costs) // 10] * items) if costs else None,
            cost_usd_high=_money(costs[(len(costs) * 9) // 10] * items) if costs else None,
        )
        return out
    judge_input = (
        settings.evaluation_judge_max_chunks * settings.evaluation_judge_max_chunk_chars
        + settings.evaluation_judge_max_answer_chars // 2
    ) // _CHARS_PER_TOKEN
    input_tokens = items * (ASSUMED_ANSWER_INPUT_TOKENS + judged * judge_input)
    output_tokens = items * (ASSUMED_ANSWER_OUTPUT_TOKENS + judged * ASSUMED_JUDGE_OUTPUT_TOKENS)
    cost = estimate_cost(
        *answer_model,
        input_tokens=items * ASSUMED_ANSWER_INPUT_TOKENS,
        output_tokens=items * ASSUMED_ANSWER_OUTPUT_TOKENS,
    )
    if judge_model is not None:
        cost += estimate_cost(
            *judge_model,
            input_tokens=items * judged * judge_input,
            output_tokens=items * judged * ASSUMED_JUDGE_OUTPUT_TOKENS,
        )
    out.update(
        basis=BASIS_HEURISTIC,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        cost_usd_low=None if unpriced else _money(float(cost) * _LOW),
        cost_usd_high=None if unpriced else _money(float(cost) * _HIGH),
    )
    return out
