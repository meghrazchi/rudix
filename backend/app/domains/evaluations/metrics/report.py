"""The metric report of a run target: headline metrics, refusal, operations, breakdowns (R18-05).

Stored under ``metric_report`` next to the unchanged summary keys. Breakdown dimensions are
``tag``, ``language`` (question language), ``document_type`` (file type of the first expected
document), ``difficulty`` (question field; ``unspecified`` when unset) and
``expected_behavior``. A question with several tags counts in each tag group. A group holds
the same quality metrics, each with its own interval, and the group's counts.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from app.domains.evaluations.metrics import METHOD_HEURISTIC, REPORT_VERSION
from app.domains.evaluations.metrics.aggregate import QuestionUnit, counts_of, scope_blocks
from app.domains.evaluations.metrics.bootstrap import StatsConfig
from app.domains.evaluations.metrics.ops_report import operations_report

DIMENSIONS = ("tag", "language", "document_type", "difficulty", "expected_behavior")
MAX_GROUPS_PER_DIMENSION = 50
WEIGHTING = "question weight (default 1), applied to quality metrics and refusal counts"


def _groups(units: Sequence[QuestionUnit], dimension: str) -> dict[str, list[QuestionUnit]]:
    grouped: dict[str, list[QuestionUnit]] = {}
    for unit in units:
        for value in unit.dimensions.get(dimension) or []:
            grouped.setdefault(value, []).append(unit)
    ranked = sorted(grouped.items(), key=lambda pair: (-len(pair[1]), pair[0]))
    return dict(ranked[:MAX_GROUPS_PER_DIMENSION])


def breakdowns(units: Sequence[QuestionUnit], *, config: StatsConfig) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for dimension in DIMENSIONS:
        groups: dict[str, Any] = {}
        for value, members in sorted(_groups(units, dimension).items()):
            metrics, refusal = scope_blocks(
                members, config=config.for_groups(), scope=f"{dimension}={value}"
            )
            groups[value] = {
                "questions": len(members),
                "counts": counts_of(members).as_dict(),
                "metrics": metrics,
                "refusal": refusal,
            }
        out[dimension] = groups
    return out


def build_report(
    units: Sequence[QuestionUnit], *, k: int, config: StatsConfig, trials: int = 1
) -> dict[str, Any]:
    counts = counts_of(units)
    metrics, refusal = scope_blocks(units, config=config, scope="run")
    return {
        "version": REPORT_VERSION,
        "method": METHOD_HEURISTIC,
        "k": k,
        "trials": trials,
        "statistics": {**config.as_dict(), "weighting": WEIGHTING},
        "questions": len(units),
        "counts": counts.as_dict(),
        "metrics": metrics,
        "refusal": refusal,
        "operations": operations_report(units, config=config, scope="run"),
        "breakdowns": breakdowns(units, config=config),
    }


REPORT_KEY = "metric_report"


def strip_report(summary: Mapping[str, Any]) -> dict[str, Any]:
    """The summary without the (large) metric report, also inside ``comparison_targets``:
    for list responses, task results and logs. The run detail keeps the full summary."""
    slim = {key: value for key, value in summary.items() if key != REPORT_KEY}
    targets = slim.get("comparison_targets")
    if isinstance(targets, list):
        slim["comparison_targets"] = [
            {k: v for k, v in target.items() if k != REPORT_KEY}
            if isinstance(target, dict)
            else target
            for target in targets
        ]
    return slim
