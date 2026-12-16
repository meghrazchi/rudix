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

from app.domains.evaluations.metrics import METHOD_HEURISTIC
from app.domains.evaluations.metrics.bootstrap import StatsConfig, bootstrap_interval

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


def _weighted_mean(
    values: Sequence[float], weights: Sequence[float], index: Sequence[int]
) -> float | None:
    total = sum(weights[i] for i in index)
    return sum(values[i] * weights[i] for i in index) / total if total > 0 else None


def _block(
    value: float | None,
    n: int,
    interval: Any,
    counts: Counts,
    *,
    method: str = METHOD_HEURISTIC,
    **extra: Any,
) -> dict[str, Any]:
    return {
        "value": _round(value),
        "n": n,
        "ci": interval.as_dict() if interval is not None else None,
        "method": method,
        "errored": counts.errored,
        "skipped": counts.skipped + counts.reference_missing,
        **extra,
    }


def mean_block(
    units: Sequence[QuestionUnit],
    family: str,
    name: str,
    *,
    config: StatsConfig,
    scope: str,
) -> dict[str, Any]:
    counts = counts_of(units)
    pairs = [
        (value, unit.weight)
        for unit in units
        if (value := unit_value(unit, family, name)) is not None
    ]
    values = [p[0] for p in pairs]
    weights = [p[1] for p in pairs]
    if not values:
        return _block(None, 0, None, counts)
    everything = list(range(len(values)))
    interval = bootstrap_interval(
        len(values),
        lambda index: _weighted_mean(values, weights, index),
        config=config,
        key=f"{scope}|{family}.{name}",
    )
    return _block(_weighted_mean(values, weights, everything), len(values), interval, counts)


def quality_blocks(
    units: Sequence[QuestionUnit], *, config: StatsConfig, scope: str
) -> dict[str, dict[str, dict[str, Any]]]:
    out: dict[str, dict[str, dict[str, Any]]] = {}
    for family, name in QUALITY_METRICS:
        out.setdefault(family, {})[name] = mean_block(
            units, family, name, config=config, scope=scope
        )
    return out


@dataclass(frozen=True)
class _Refusal:
    weight: float
    expected: float
    refused: float


def _refusal_stats(rows: Sequence[_Refusal], index: Sequence[int]) -> dict[str, float | None]:
    true_positive = refusals = expected = correct = total = 0.0
    for i in index:
        row = rows[i]
        true_positive += row.weight * row.expected * row.refused
        refusals += row.weight * row.refused
        expected += row.weight * row.expected
        correct += row.weight * (row.refused if row.expected else 1.0 - row.refused)
        total += row.weight
    return {
        "precision": true_positive / refusals if refusals > 0 else None,
        "recall": true_positive / expected if expected > 0 else None,
        "accuracy": correct / total if total > 0 else None,
    }


def refusal_block(
    units: Sequence[QuestionUnit], *, config: StatsConfig, scope: str
) -> dict[str, Any]:
    counts = counts_of(units)
    rows: list[_Refusal] = []
    for unit in units:
        flags: list[dict[str, Any]] = [
            r["refusal"] for r in unit.records if isinstance(r.get("refusal"), dict)
        ]
        if not flags:
            continue
        rows.append(
            _Refusal(
                weight=unit.weight,
                expected=1.0 if flags[0].get("expected_refuse") else 0.0,
                refused=sum(1.0 for f in flags if f.get("refused")) / len(flags),
            )
        )
    everything = list(range(len(rows)))
    point = _refusal_stats(rows, everything)
    out: dict[str, Any] = {}
    for name in ("precision", "recall", "accuracy"):
        interval = bootstrap_interval(
            len(rows),
            lambda index, name=name: _refusal_stats(rows, index)[name],  # type: ignore[misc]
            config=config,
            key=f"{scope}|refusal.{name}",
        )
        out[name] = _block(
            point[name], len(rows) if point[name] is not None else 0, interval, counts
        )
    out["expected_refusals"] = int(sum(1 for r in rows if r.expected))
    out["refusals"] = round(sum(r.refused for r in rows))
    return out
