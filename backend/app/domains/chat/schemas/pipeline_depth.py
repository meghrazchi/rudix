"""Adaptive pipeline depth record of the answer trust metadata (1.2.0, R12-07).

Present only when an adaptive depth setting is on. It explains which optional stages ran or
were skipped for this question and why. Names, levels, reasons, and counts only: never
question or document text.
"""

from typing import Literal

from pydantic import BaseModel, Field

AdaptiveStage = Literal[
    "query_rewriting",
    "query_decomposition",
    "grounded_verification",
    "conflict_detection",
]
AdaptiveDecision = Literal["ran", "skipped", "capped"]
AdaptiveReason = Literal[
    # Rewriting and decomposition.
    "simple_question",
    "moderate_question",
    "complex_question",
    # Grounded verification.
    "strict_mode",
    "policy_required",
    "high_risk_question",
    "low_confidence",
    "sampled",
    "confident_answer",
    # Conflict detection.
    "source_disagreement",
    "comparison_question",
    "no_source_disagreement",
]


class AdaptiveStageRecord(BaseModel):
    """One adaptive decision. On ``query_rewriting`` (``ran``) and ``query_decomposition``
    (``capped``: fewer sub-queries than configured) ``max_sub_queries`` is the sub-query cap
    passed to the rewriter (``0``: no decomposition). ``signals`` lists the disagreement
    kinds (``numbers``, ``dates``, ``negation``) behind a conflict decision."""

    stage: AdaptiveStage
    decision: AdaptiveDecision
    reason: AdaptiveReason
    max_sub_queries: int | None = None
    signals: list[str] = Field(default_factory=list)


class PipelineDepthRecord(BaseModel):
    """The question's complexity level and signals, and the adaptive decisions taken."""

    question_complexity: Literal["simple", "moderate", "complex"]
    complexity_signals: list[str] = Field(default_factory=list)
    decisions: list[AdaptiveStageRecord] = Field(default_factory=list)
