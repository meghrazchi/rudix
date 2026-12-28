"""``agent_task``: the question is an agent task run through the real agent loop (R13-08).

Wraps ``_evaluate_task`` of the agent-task evaluation (side-effect tools stubbed, no external
MCP servers, the run is stored like any agent run of the principal, and no chat session or
chat quota is touched). A task whose spec is invalid or whose run raised is a permanent error
with the safe code of that module.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from app.domains.evaluations.executors.base import ExecutorBase
from app.domains.evaluations.executors.errors import ExecutorFailure
from app.domains.evaluations.executors.types import (
    EXECUTOR_AGENT_TASK,
    ExecutionTarget,
    QuestionLike,
)

if TYPE_CHECKING:
    from app.workers.evaluation.question import EvaluationQuestionComputation
    from app.workers.evaluation.target import RunContext


class AgentTaskExecutor(ExecutorBase):
    name = EXECUTOR_AGENT_TASK

    async def compute(
        self, ctx: RunContext, question: QuestionLike, target: ExecutionTarget
    ) -> EvaluationQuestionComputation:
        from app.workers.evaluation.agent_task import _evaluate_task, require_user_principal

        principal = require_user_principal(ctx.pipeline_principal)
        outcome = await _evaluate_task(ctx, principal, question)
        if outcome.score is None:
            code = str(outcome.computed.details.get("error_type") or "agent_run_failed")
            raise ExecutorFailure(code)
        return outcome.computed
