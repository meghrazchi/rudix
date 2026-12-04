"""Token, call, repair, and cache metrics of an evaluation run (1.2.0, R12-11).

Computed from the per-question metrics the chat-pipeline path fills from the token ledger:

- ``tokens_per_question``: mean input plus output tokens of the questions that completed
  (every provider call of the run: embeddings, rewrite, rerank, generation, repair,
  verifier, refiner, conflict detection);
- ``token_input_count_per_question``, ``token_output_count_per_question``,
  ``token_cached_count_per_question`` (prompt tokens served from the provider cache);
- ``llm_calls_per_question``: mean traced provider calls (``None`` on the legacy path);
- ``repair_rate``: share of questions whose answer needed a repair (a helper-model repair,
  a regeneration, or the fallback parser);
- ``cache_hit_rates``: share of questions served by the answer, retrieval, and rewrite caches
  (warm runs; a cold run bypasses the caches and reports zeros);
- aliases the quality gate (F149) and the A/B comparison (F304) read:
  ``cost_usd_per_question``, ``refusal_accuracy_score``, and ``latency_ms_p95``.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:  # pragma: no cover - typing only (the metrics service imports this module)
    from app.domains.evaluations.services.evaluation_metrics_service import (
        EvaluationQuestionMetrics,
    )

CACHE_NAMES = ("answer", "retrieval", "rewrite")


def _per_question(total: float, count: int, digits: int) -> float | None:
    return round(total / count, digits) if count > 0 else None


def _rate(flags: Sequence[bool]) -> float | None:
    return round(sum(1 for flag in flags if flag) / len(flags), 4) if flags else None


def _p95(values: Sequence[int]) -> float | None:
    """Nearest-rank 95th percentile."""
    if not values:
        return None
    ordered = sorted(values)
    return float(ordered[max(0, math.ceil(0.95 * len(ordered)) - 1)])


def summarize_token_metrics(
    metrics: Sequence[EvaluationQuestionMetrics], *, success_count: int
) -> dict[str, Any]:
    input_total = sum(item.token_input_count for item in metrics)
    output_total = sum(item.token_output_count for item in metrics)
    cached_total = sum(item.token_cached_count for item in metrics)
    calls = [item.llm_call_count for item in metrics if item.llm_call_count is not None]
    repairs = [item.repair_applied for item in metrics if item.repair_applied is not None]
    cache_runs = [item.cache_hits for item in metrics if item.cache_hits is not None]
    refusal = [item.refusal_accuracy for item in metrics if item.refusal_accuracy is not None]
    cost_total = sum(item.cost_usd for item in metrics)
    return {
        "token_cached_count_total": cached_total,
        "tokens_per_question": _per_question(input_total + output_total, success_count, 2),
        "token_input_count_per_question": _per_question(input_total, success_count, 2),
        "token_output_count_per_question": _per_question(output_total, success_count, 2),
        "token_cached_count_per_question": _per_question(cached_total, success_count, 2),
        "llm_call_count_total": sum(calls) if calls else None,
        "llm_calls_per_question": _per_question(sum(calls), len(calls), 2),
        "repair_rate": _rate(repairs),
        "cache_hit_rates": (
            {name: _rate([bool(hits.get(name)) for hits in cache_runs]) for name in CACHE_NAMES}
            if cache_runs
            else None
        ),
        "cost_usd_per_question": _per_question(cost_total, success_count, 6),
        "refusal_accuracy_score": (round(sum(refusal) / len(refusal), 4) if refusal else None),
        "latency_ms_p95": _p95([item.latency_ms for item in metrics]),
    }
