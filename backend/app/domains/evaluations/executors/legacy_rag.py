"""``legacy_rag``: the evaluation worker's own retrieve, rerank, generate path.

The code is the one of ``app.workers.evaluation.question`` (reached through the runner and the
facade, as before); this executor only puts it behind the interface. The single task engine
and run engine v2 both call ``compute``, so both produce the same results.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from app.domains.evaluations.executors.base import ExecutorBase
from app.domains.evaluations.executors.types import (
    EXECUTOR_LEGACY_RAG,
    ExecutionTarget,
    QuestionLike,
)
from app.workers.evaluation.runners import run_legacy_rag

if TYPE_CHECKING:
    from app.workers.evaluation.question import EvaluationQuestionComputation
    from app.workers.evaluation.target import RunContext


class LegacyRagExecutor(ExecutorBase):
    name = EXECUTOR_LEGACY_RAG

    async def compute(
        self, ctx: RunContext, question: QuestionLike, target: ExecutionTarget
    ) -> EvaluationQuestionComputation:
        return await run_legacy_rag(ctx, question, target)
