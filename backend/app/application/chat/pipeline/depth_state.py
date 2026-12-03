"""Adaptive pipeline depth state of one chat run (1.2.0, R12-07).

Kept apart from ``adaptive_depth.py`` (which needs ``ChatContext``) so the context can hold
it without an import cycle.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field

from app.domains.chat.schemas.pipeline_depth import (
    AdaptiveDecision,
    AdaptiveReason,
    AdaptiveStage,
    AdaptiveStageRecord,
    PipelineDepthRecord,
)
from app.domains.chat.services.question_complexity import QuestionComplexityResult


@dataclass
class DepthState:
    # The question's complexity, classified once on first use.
    complexity: QuestionComplexityResult | None = None
    decisions: list[AdaptiveStageRecord] = field(default_factory=list)

    def add(
        self,
        stage: AdaptiveStage,
        decision: AdaptiveDecision,
        reason: AdaptiveReason,
        *,
        max_sub_queries: int | None = None,
        signals: Sequence[str] = (),
    ) -> AdaptiveStageRecord:
        record = AdaptiveStageRecord(
            stage=stage,
            decision=decision,
            reason=reason,
            max_sub_queries=max_sub_queries,
            signals=list(signals),
        )
        self.decisions.append(record)
        return record

    def to_record(self, complexity: QuestionComplexityResult) -> PipelineDepthRecord:
        return PipelineDepthRecord(
            question_complexity=complexity.level,
            complexity_signals=list(complexity.signals),
            decisions=[record.model_copy() for record in self.decisions],
        )
