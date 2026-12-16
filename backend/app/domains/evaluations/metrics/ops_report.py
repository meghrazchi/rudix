"""Operational aggregates: latency percentiles per stage, tokens, model calls, cost (R18-05).

Items are the unit here (not questions) and weights do not apply: these numbers describe the
system, not answer quality. Percentiles are nearest-rank and carry no interval (resampling a
percentile of thousands of items is costly and the sample is the whole run); means carry the
bootstrap interval.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from app.domains.evaluations.metrics import METHOD_MEASURED
from app.domains.evaluations.metrics.aggregate import QuestionUnit, counts_of
from app.domains.evaluations.metrics.bootstrap import StatsConfig, bootstrap_interval
from app.domains.evaluations.metrics.operations import percentile

MEAN_FIELDS = ("input_tokens", "output_tokens", "model_calls", "cost_usd")


def _mean(values: Sequence[float], index: Sequence[int]) -> float | None:
    return sum(values[i] for i in index) / len(index) if index else None


def _round(value: float | None, digits: int) -> float | None:
    return round(value, digits) if value is not None else None


def operations_report(
    units: Sequence[QuestionUnit], *, config: StatsConfig, scope: str
) -> dict[str, Any]:
    counts = counts_of(units)
    ops = [
        record["operations"]
        for unit in units
        for record in unit.records
        if isinstance(record.get("operations"), dict)
    ]
    scope_counts = {"errored": counts.errored, "skipped": counts.skipped + counts.reference_missing}
    stages: dict[str, list[float]] = {}
    for op in ops:
        for stage, value in (op.get("latency_ms") or {}).items():
            stages.setdefault(stage, []).append(float(value))
    latency = {
        stage: {
            "p50": _round(percentile(values, 0.5), 2),
            "p95": _round(percentile(values, 0.95), 2),
            "n": len(values),
            "method": METHOD_MEASURED,
            **scope_counts,
        }
        for stage, values in sorted(stages.items())
    }
    means: dict[str, Any] = {}
    for name in MEAN_FIELDS:
        values = [float(op[name]) for op in ops if op.get(name) is not None]
        everything = list(range(len(values)))
        interval = bootstrap_interval(
            len(values),
            lambda index, values=values: _mean(values, index),  # type: ignore[misc]
            config=config,
            key=f"{scope}|operations.{name}",
        )
        value = _mean(values, everything)
        means[name] = {
            "value": _round(value, 6),
            "n": len(values),
            "ci": interval.as_dict() if interval is not None else None,
            "method": METHOD_MEASURED,
            "total": _round(sum(values), 6) if values else None,
            **scope_counts,
        }
    return {"latency_ms": latency, "per_item": means}
