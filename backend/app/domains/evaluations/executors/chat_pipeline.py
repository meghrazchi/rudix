"""``chat_pipeline``: the question goes through ``ChatPipeline`` (R12-11).

Wraps ``_evaluate_question_chat_pipeline_async`` (the evaluation transport of the chat
pipeline: no user session is written, no question quota is checked or counted, the result
caches are bypassed in ``cold`` mode). A refusal of the pipeline carries its safe code.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from app.application.chat.pipeline.errors import ChatPipelineError
from app.domains.evaluations.executors.base import ExecutorBase
from app.domains.evaluations.executors.errors import ERROR_ITEM_FAILED, classify_error
from app.domains.evaluations.executors.types import (
    EXECUTOR_CHAT_PIPELINE,
    ExecutionTarget,
    ExecutorError,
    QuestionLike,
)
from app.workers.evaluation.runners import run_chat_pipeline

if TYPE_CHECKING:
    from app.workers.evaluation.question import EvaluationQuestionComputation
    from app.workers.evaluation.target import RunContext

_TRANSIENT_STATUSES = frozenset({429, 502, 503, 504})


class ChatPipelineExecutor(ExecutorBase):
    name = EXECUTOR_CHAT_PIPELINE

    async def compute(
        self, ctx: RunContext, question: QuestionLike, target: ExecutionTarget
    ) -> EvaluationQuestionComputation:
        return await run_chat_pipeline(ctx, question, target)

    def classify(self, exc: Exception) -> ExecutorError:
        cause = exc.__cause__
        if isinstance(cause, ChatPipelineError):
            # The pipeline maps every provider failure (a bad key, a policy block) to a
            # 503, so the underlying error decides first; the status code only when the
            # cause is unknown.
            if cause.__cause__ is not None:
                known = classify_error(cause.__cause__)
                if known.code != ERROR_ITEM_FAILED:
                    return known
            return ExecutorError(cause.code, cause.status_code in _TRANSIENT_STATUSES)
        return super().classify(exc)
