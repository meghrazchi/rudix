"""Build the comparison of two runs' items (R18-07). Pure functions over loaded rows.

Items pair by question, and only when both runs measured the same question text and rules
(``question_hash``) and scored it; trials are averaged first. Fingerprint differences come
first: they say what else changed. Regressions are flagged only for comparable runs (the same
pinned dataset version).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from app.domains.evaluations.comparison.stats import paired_difference
from app.domains.evaluations.fingerprint import differing_fields, parse_fingerprint
from app.domains.evaluations.judge import PASS_THRESHOLD
from app.domains.evaluations.metrics.aggregate import JUDGE_REPORT_METRICS, QUALITY_METRICS
from app.domains.evaluations.metrics.bootstrap import StatsConfig
from app.models.enums import EvaluationRunItemStatus as ItemStatus

LOWER_IS_BETTER = frozenset({"answer.forbidden_content_violation"})
REFUSAL_KEY = "refusal.accuracy"
# The correctness signals of the pass rule, best first.
SIGNALS = ("judge.correctness", "answer.correctness", "retrieval.hit_rate_at_k")
# Fingerprint fields that change what a judged score means.
JUDGE_FIELDS = frozenset(
    {
        "judge_provider",
        "judge_model",
        "judge_prompt_version",
        "judge_rubric_versions",
        "judge_limits",
    }
)


@dataclass
class QuestionData:
    """One question of one target of a run."""

    question_hash: str
    weight: float = 1.0
    records: list[dict[str, Any]] = field(default_factory=list)
    errored: int = 0
    item_id: UUID | None = None


@dataclass
class RunData:
    run_id: UUID
    evaluation_set_id: UUID
    dataset_version_id: UUID | None
    fingerprint: Mapping[str, Any] | None
    questions: dict[UUID, QuestionData] = field(default_factory=dict)


@dataclass(frozen=True)
class CompareOptions:
    stats: StatsConfig
    tolerance: float
    permutations: int
    min_pairs: int = 10


def _number(value: Any) -> float | None:
    if isinstance(value, int | float):
        return float(value)
    return None


def _mean(values: list[float]) -> float | None:
    return sum(values) / len(values) if values else None


def value_of(data: QuestionData, key: str) -> float | None:
    """The question's value of one metric: the mean over its scored trials."""
    values: list[float] = []
    for record in data.records:
        if key == REFUSAL_KEY:
            flags = record.get("refusal")
            if isinstance(flags, Mapping):
                values.append(float(bool(flags.get("expected_refuse")) == bool(flags["refused"])))
            continue
        family, name = key.split(".", 1)
        value = _number((record.get(family) or {}).get(name))
        if value is not None:
            values.append(value)
    return _mean(values)


def passed(data: QuestionData, signals: Sequence[str] = SIGNALS) -> bool:
    """Scored, refused exactly when expected, no forbidden content, and the first of
    ``signals`` the question has (judge, then heuristic, then retrieval hit rate) at least
    one half."""
    if not data.records or data.errored:
        return False
    refusal = value_of(data, REFUSAL_KEY)
    if refusal is not None and refusal < PASS_THRESHOLD:
        return False
    violation = value_of(data, "answer.forbidden_content_violation")
    if violation is not None and violation >= PASS_THRESHOLD:
        return False
    for key in signals:
        value = value_of(data, key)
        if value is not None:
            return value >= PASS_THRESHOLD
    return True


def paired_ids(reference: RunData, candidate: RunData) -> list[UUID]:
    return sorted(
        (
            question_id
            for question_id, mine in candidate.questions.items()
            if (other := reference.questions.get(question_id)) is not None
            and other.question_hash == mine.question_hash
            and other.records
            and mine.records
        ),
        key=str,
    )


def fingerprint_differences(reference: RunData, candidate: RunData) -> list[dict[str, Any]]:
    left, right = parse_fingerprint(reference.fingerprint), parse_fingerprint(candidate.fingerprint)
    left_json, right_json = left.to_json(), right.to_json()
    return [
        {"field": name, "reference": left_json[name], "candidate": right_json[name]}
        for name in differing_fields(left, right)
    ]


def same_judge(reference: RunData, candidate: RunData) -> bool:
    differences = fingerprint_differences(reference, candidate)
    return not any(difference["field"] in JUDGE_FIELDS for difference in differences)


def build_comparison(
    reference: RunData, candidate: RunData, *, options: CompareOptions
) -> dict[str, Any]:
    ids = paired_ids(reference, candidate)
    comparable = reference.dataset_version_id == candidate.dataset_version_id
    changed = sum(
        1
        for question_id, mine in candidate.questions.items()
        if question_id in reference.questions
        and reference.questions[question_id].question_hash != mine.question_hash
    )
    metrics: dict[str, dict[str, Any]] = {}
    judge_comparable = same_judge(reference, candidate)
    names = [f"{family}.{name}" for family, name in (*QUALITY_METRICS, *JUDGE_REPORT_METRICS)]
    for key in (*names, REFUSAL_KEY):
        rows = [
            (before, after, candidate.questions[question_id].weight)
            for question_id in ids
            if (before := value_of(reference.questions[question_id], key)) is not None
            and (after := value_of(candidate.questions[question_id], key)) is not None
        ]
        if not rows:
            continue
        block = paired_difference(
            [row[0] for row in rows],
            [row[1] for row in rows],
            [row[2] for row in rows],
            config=options.stats,
            tolerance=options.tolerance,
            permutations=options.permutations,
            key=f"compare|{key}",
            higher_is_better=key not in LOWER_IS_BETTER,
            min_pairs=options.min_pairs,
        )
        if not comparable:
            block["regression"] = block["improvement"] = False
        if key.startswith("judge.") and not judge_comparable:
            block["regression"] = block["improvement"] = False
            block["not_comparable_reason"] = "judge_differs"
        metrics[key] = block
    return {
        "reference_run_id": str(reference.run_id),
        "candidate_run_id": str(candidate.run_id),
        "fingerprint_differences": fingerprint_differences(reference, candidate),
        "comparable": comparable,
        "not_comparable_reason": None if comparable else "dataset_version_differs",
        "tolerance": options.tolerance,
        "items": {
            "paired": len(ids),
            "only_reference": len(set(reference.questions) - set(candidate.questions)),
            "only_candidate": len(set(candidate.questions) - set(reference.questions)),
            "changed_question": changed,
            "errored_reference": sum(q.errored for q in reference.questions.values()),
            "errored_candidate": sum(q.errored for q in candidate.questions.values()),
        },
        "metrics": metrics,
        "regressions": sorted(key for key, block in metrics.items() if block.get("regression")),
        "improvements": sorted(key for key, block in metrics.items() if block.get("improvement")),
    }


def changed_questions(reference: RunData, candidate: RunData) -> list[tuple[UUID, str]]:
    """``(question id, "regressed" | "fixed")`` of the questions that changed between pass and
    fail, in question id order. A question that errored counts as a fail."""
    changes: list[tuple[UUID, str]] = []
    usable = SIGNALS if same_judge(reference, candidate) else SIGNALS[1:]
    for question_id in sorted(set(reference.questions) & set(candidate.questions), key=str):
        before, after = reference.questions[question_id], candidate.questions[question_id]
        if before.question_hash != after.question_hash:
            continue
        if not (before.records or before.errored) or not (after.records or after.errored):
            continue
        # Both sides are judged by the same signal, or one metric's scale decides the change.
        signal = next(
            (
                (key,)
                for key in usable
                if value_of(before, key) is not None and value_of(after, key) is not None
            ),
            (),
        )
        was, now = passed(before, signal), passed(after, signal)
        if was != now:
            changes.append((question_id, "fixed" if now else "regressed"))
    return changes


def is_scored(status: str) -> bool:
    return status == ItemStatus.scored.value
