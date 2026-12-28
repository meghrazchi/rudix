"""Summary of an agent-task run from stored items (R18-03).

The single task engine summarizes the scores it holds in memory; the run engine rebuilds the
same numbers from the stored result details (``agent_score`` and the observation fields), so
any delivery can finalize a run.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from app.domains.evaluations.services.agent_task_metrics import (
    AgentTaskObservation,
    AgentTaskScore,
    summarize_agent_tasks,
)
from app.models.enums import EvaluationRunItemStatus as ItemStatus

Row = tuple[int, UUID, str, dict[str, Any] | None]


def score_of(details: dict[str, Any] | None) -> AgentTaskScore | None:
    raw = details.get("agent_score") if isinstance(details, dict) else None
    if not isinstance(raw, dict):
        return None
    try:
        return AgentTaskScore(
            **{
                **raw,
                "failure_reasons": tuple(raw.get("failure_reasons") or ()),
                "forbidden_called": tuple(raw.get("forbidden_called") or ()),
            }
        )
    except TypeError:
        return None


def _observation_of(details: dict[str, Any]) -> AgentTaskObservation:
    return AgentTaskObservation(
        status=str(details.get("agent_run_status") or "completed"),
        runtime_engine=details.get("runtime_engine"),
        budget_reached=details.get("budget_reached"),
    )


def agent_summary_parts(
    rows: list[Row], *, errored: int
) -> tuple[dict[str, Any], dict[str, float | None]]:
    """The ``agent_*`` summary keys and the 1.0/0.0 success per question of one target."""
    scores: list[AgentTaskScore] = []
    observations: list[AgentTaskObservation] = []
    per_question: dict[str, list[float]] = {}
    for _target, question_id, status, details in rows:
        if status not in (ItemStatus.scored.value, ItemStatus.errored.value):
            continue
        score = score_of(details) if status == ItemStatus.scored.value else None
        # An errored task counts 0.0 for its question, as on the single task engine.
        per_question.setdefault(str(question_id), []).append(
            1.0 if score is not None and score.success else 0.0
        )
        if score is not None and details is not None:
            scores.append(score)
            observations.append(_observation_of(details))
    keys = summarize_agent_tasks(scores, observations, failed_count=errored)
    question_scores: dict[str, float | None] = {
        question: round(sum(values) / len(values), 4) for question, values in per_question.items()
    }
    return keys, question_scores
