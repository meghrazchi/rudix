"""Plan stage limits (0.9.0, R09-09).

``org_quota_policy.stage_limits`` maps an optional chat pipeline stage that calls a model to
``true`` (allowed) or ``false`` (excluded by the plan). A missing key means allowed, and a
``null`` policy value means every stage is allowed, which is the behaviour before 0.9.0.
The chat pipeline reads these through ``app/application/chat/pipeline/stage_gates.py``; a
plan exclusion wins over feature flags, RAG profiles, and AI response policies.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Literal, get_args

OptionalStage = Literal[
    "query_rewriting",
    "rerank",
    "conflict_detection",
    "grounded_verification",
    "planner_critic_refiner",
    "tree_search",
    "graph_rag",
    "chat_tool_orchestration",
]
OPTIONAL_STAGES: tuple[OptionalStage, ...] = get_args(OptionalStage)
StageLimits = dict[OptionalStage, bool]


class UnknownStageError(ValueError):
    """A stage-limits mapping names a stage that is not an ``OptionalStage``."""

    def __init__(self, stages: list[str]) -> None:
        self.stages = stages
        super().__init__(f"unknown stages: {', '.join(stages)}")


def validate_stage_limits(value: Mapping[str, object] | None) -> StageLimits | None:
    """Return a typed copy of ``value``; ``None`` stays ``None`` (everything allowed).

    Raises ``UnknownStageError`` for a name outside ``OPTIONAL_STAGES`` and ``ValueError``
    for a value that is not a boolean.
    """
    if value is None:
        return None
    unknown = sorted(name for name in value if name not in OPTIONAL_STAGES)
    if unknown:
        raise UnknownStageError(unknown)
    result: StageLimits = {}
    for stage in OPTIONAL_STAGES:
        if stage not in value:
            continue
        allowed = value[stage]
        if not isinstance(allowed, bool):
            raise ValueError(f"stage_limits.{stage} must be true or false")
        result[stage] = allowed
    return result


def excluded_stages(limits: Mapping[str, object] | None) -> frozenset[OptionalStage]:
    """Stages the limits exclude; tolerant of stored junk (unknown keys are ignored and
    only an explicit ``false`` excludes)."""
    if not limits:
        return frozenset()
    return frozenset(stage for stage in OPTIONAL_STAGES if limits.get(stage) is False)
