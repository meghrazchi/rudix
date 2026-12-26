"""Aggregates of the per-item records over questions (R18-05).

Units are questions: the records of a question's scored trials are averaged first, so trials
do not count as extra questions. Quality metrics are weighted means (the question ``weight``,
default 1); the choice is recorded in the report (``weighting``). Operational numbers are plain
statistics over items. Every block reports the value, the number of questions (items for
operations) it is based on, the bootstrap interval, the method, and next to it the errored and
skipped counts of its scope. A metric no scored item can supply is ``None``, never zero.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from app.domains.evaluations.judge import JUDGE_METRICS, METHOD_JUDGE
from app.domains.evaluations.metrics import METHOD_HEURISTIC
from app.domains.evaluations.metrics.bootstrap import (
    MIN_UNITS,
    SKIP_NO_VALUE,
    SKIP_TOO_FEW,
    Interval,
    Statistic,
    StatsConfig,
    Sums,
    bootstrap_many,
)

QUALITY_METRICS: tuple[tuple[str, str], ...] = (
    ("retrieval", "hit_rate_at_k"),
    ("retrieval", "mrr"),
    ("retrieval", "recall_at_k"),
    ("retrieval", "precision_at_k"),
    ("retrieval", "ndcg_at_k"),
    ("answer", "faithfulness"),
    ("answer", "correctness"),
    ("answer", "correctness_required_facts"),
    ("answer", "correctness_expected_answer"),
    ("answer", "relevance"),
    ("answer", "citation_precision"),
    ("answer", "citation_recall"),
    ("answer", "language_match"),
    ("answer", "forbidden_content_violation"),
)


# R18-06: present only when a scored item was judged, so runs without a judge report as before.
JUDGE_REPORT_METRICS: tuple[tuple[str, str], ...] = tuple(("judge", name) for name in JUDGE_METRICS)


def quality_metrics_of(units: Sequence[QuestionUnit]) -> tuple[tuple[str, str], ...]:
    judged = any("judge" in record for unit in units for record in unit.records)
    return QUALITY_METRICS + (JUDGE_REPORT_METRICS if judged else ())


UNAVAILABLE_METRICS = frozenset({("answer", "relevance")})
METHOD_UNAVAILABLE = "unavailable"


@dataclass
class QuestionUnit:
    """One question of a run: its scored item records and the counts of the others."""

    question_id: str
    weight: float = 1.0
    dimensions: dict[str, list[str]] = field(default_factory=dict)
    records: list[dict[str, Any]] = field(default_factory=list)
    errored: int = 0
    skipped: int = 0
    reference_missing: int = 0


@dataclass(frozen=True)
class Counts:
    scored: int
    errored: int
    skipped: int
    reference_missing: int

    def as_dict(self) -> dict[str, int]:
        return {
            "scored": self.scored,
            "errored": self.errored,
            "skipped": self.skipped,
            "reference_missing": self.reference_missing,
        }


def counts_of(units: Sequence[QuestionUnit]) -> Counts:
    return Counts(
        scored=sum(len(unit.records) for unit in units),
        errored=sum(unit.errored for unit in units),
        skipped=sum(unit.skipped for unit in units),
        reference_missing=sum(unit.reference_missing for unit in units),
    )


def _round(value: float | None) -> float | None:
    return round(value, 4) if value is not None else None


def unit_value(unit: QuestionUnit, family: str, name: str) -> float | None:
    values = [
        value
        for record in unit.records
        if isinstance((value := (record.get(family) or {}).get(name)), int | float)
        and not isinstance(value, bool)
    ]
    return sum(values) / len(values) if values else None


def _block(
    value: float | None,
    n: int,
    interval: Interval | None,
    counts: Counts,
    skipped_reason: str | None,
    *,
    method: str = METHOD_HEURISTIC,
    **extra: Any,
) -> dict[str, Any]:
    block: dict[str, Any] = {
        "value": _round(value),
        "n": n,
        "ci": interval.as_dict() if interval is not None else None,
        "method": method,
        "errored": counts.errored,
        "skipped": counts.skipped + counts.reference_missing,
        **extra,
    }
    if interval is None:
        block["ci_skipped"] = skipped_reason or SKIP_NO_VALUE
    return block


def _ratio(numerator: str, denominator: str) -> Statistic:
    def statistic(sums: Sums) -> float | None:
        total = sums(denominator)
        return sums(numerator) / total if total > 0 else None

    return statistic


def _metric_columns(
    units: Sequence[QuestionUnit],
) -> tuple[dict[str, list[float]], dict[str, int], dict[tuple[float, ...], str]]:
    """Per-unit numerators (weight * value) and denominators (weight when present)."""
    columns: dict[str, list[float]] = {}
    present: dict[str, int] = {}
    shared: dict[tuple[float, ...], str] = {}
    for family, name in quality_metrics_of(units):
        key = f"{family}.{name}"
        numerator: list[float] = []
        denominator: list[float] = []
        for unit in units:
            value = unit_value(unit, family, name)
            numerator.append(unit.weight * value if value is not None else 0.0)
            denominator.append(unit.weight if value is not None else 0.0)
        present[key] = sum(1 for weight in denominator if weight > 0)
        if not present[key]:
            continue
        columns[f"num:{key}"] = numerator
        # Metrics with the same presence and weights share one denominator column.
        columns[f"den:{key}"] = denominator
        shared.setdefault(tuple(denominator), f"den:{key}")
    return columns, present, shared


def _refusal_columns(units: Sequence[QuestionUnit]) -> dict[str, list[float]]:
    names = ("tp", "refusals", "expected", "correct", "total")
    columns: dict[str, list[float]] = {name: [] for name in names}
    for unit in units:
        flags: list[dict[str, Any]] = [
            r["refusal"] for r in unit.records if isinstance(r.get("refusal"), dict)
        ]
        if not flags:
            row = dict.fromkeys(names, 0.0)
        else:
            expected = 1.0 if flags[0].get("expected_refuse") else 0.0
            refused = sum(1.0 for f in flags if f.get("refused")) / len(flags)
            w = unit.weight
            row = {
                "tp": w * expected * refused,
                "refusals": w * refused,
                "expected": w * expected,
                "correct": w * (refused if expected else 1.0 - refused),
                "total": w,
            }
        for name in names:
            columns[name].append(row[name])
    return columns


def _point(columns: dict[str, list[float]], numerator: str, denominator: str) -> float | None:
    total = sum(columns[denominator])
    return sum(columns[numerator]) / total if total > 0 else None


def scope_blocks(
    units: Sequence[QuestionUnit], *, config: StatsConfig, scope: str
) -> tuple[dict[str, dict[str, dict[str, Any]]], dict[str, Any]]:
    """The quality metric blocks and the refusal block of a scope, over one set of resamples."""
    counts = counts_of(units)
    columns, present, shared = _metric_columns(units)
    denominator_of = {key: shared[tuple(columns[f"den:{key}"])] for key in present if present[key]}
    refusal = _refusal_columns(units)
    columns.update({f"r:{name}": values for name, values in refusal.items()})
    statistics: dict[str, Statistic] = {
        key: _ratio(f"num:{key}", denominator_of[key]) for key in denominator_of
    }
    statistics["refusal.precision"] = _ratio("r:tp", "r:refusals")
    statistics["refusal.recall"] = _ratio("r:tp", "r:expected")
    statistics["refusal.accuracy"] = _ratio("r:correct", "r:total")
    result = bootstrap_many(len(units), columns, statistics, config=config, key=scope)

    def block(
        key: str, value: float | None, n: int, method: str = METHOD_HEURISTIC
    ) -> dict[str, Any]:
        if value is None:
            return _block(None, n, None, counts, None, method=method)
        if n < MIN_UNITS:
            return _block(value, n, None, counts, SKIP_TOO_FEW, method=method)
        interval = result.intervals.get(key)
        return _block(value, n, interval, counts, result.skipped.get(key), method=method)

    metrics: dict[str, dict[str, dict[str, Any]]] = {}
    for family, name in quality_metrics_of(units):
        key = f"{family}.{name}"
        value = _point(columns, f"num:{key}", f"den:{key}") if present[key] else None
        if family == "judge":
            method = METHOD_JUDGE
        elif (family, name) in UNAVAILABLE_METRICS:
            method = METHOD_UNAVAILABLE
        else:
            method = METHOD_HEURISTIC
        metrics.setdefault(family, {})[name] = block(key, value, present[key], method)
    flagged = sum(1 for weight in refusal["total"] if weight > 0)
    refusing = sum(1 for weight in refusal["refusals"] if weight > 0)
    expected = sum(1 for weight in refusal["expected"] if weight > 0)
    out: dict[str, Any] = {
        "precision": block("refusal.precision", _point(refusal, "tp", "refusals"), refusing),
        "recall": block("refusal.recall", _point(refusal, "tp", "expected"), expected),
        "accuracy": block("refusal.accuracy", _point(refusal, "correct", "total"), flagged),
        "expected_refusals": expected,
        "refusals": refusing,
    }
    return metrics, out
