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
from app.domains.evaluations.metrics.bootstrap import (
    MIN_UNITS,
    SKIP_NO_VALUE,
    SKIP_TOO_FEW,
    Statistic,
    StatsConfig,
    Sums,
    bootstrap_many,
)
from app.domains.evaluations.metrics.operations import percentile

MEAN_FIELDS = ("input_tokens", "output_tokens", "model_calls", "cost_usd")


def _mean_of(values: str, present: str) -> Statistic:
    def statistic(sums: Sums) -> float | None:
        count = sums(present)
        return sums(values) / count if count > 0 else None

    return statistic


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
    columns: dict[str, list[float]] = {}
    statistics: dict[str, Statistic] = {}
    present: dict[str, int] = {}
    for name in MEAN_FIELDS:
        values = [op.get(name) for op in ops]
        columns[f"v:{name}"] = [float(v) if v is not None else 0.0 for v in values]
        columns[f"p:{name}"] = [1.0 if v is not None else 0.0 for v in values]
        statistics[name] = _mean_of(f"v:{name}", f"p:{name}")
        present[name] = sum(1 for v in values if v is not None)
    result = bootstrap_many(len(ops), columns, statistics, config=config, key=f"{scope}|operations")
    means: dict[str, Any] = {}
    for name in MEAN_FIELDS:
        total = sum(columns[f"v:{name}"])
        value = total / present[name] if present[name] else None
        interval = (
            result.intervals.get(name) if value is not None and present[name] >= MIN_UNITS else None
        )
        entry: dict[str, Any] = {
            "value": _round(value, 6),
            "n": present[name],
            "ci": interval.as_dict() if interval is not None else None,
            "method": METHOD_MEASURED,
            "unit": "item",
            "total": _round(total, 6) if present[name] else None,
            **scope_counts,
        }
        if interval is None:
            entry["ci_skipped"] = (
                SKIP_NO_VALUE
                if value is None
                else SKIP_TOO_FEW
                if present[name] < MIN_UNITS
                else result.skipped.get(name, SKIP_NO_VALUE)
            )
        means[name] = entry
    return {"latency_ms": latency, "per_item": means}
