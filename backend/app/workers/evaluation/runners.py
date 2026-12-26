"""The two question runners behind the ``legacy_rag`` and ``chat_pipeline`` executors (R18-03).

Thin: they read the evaluation functions through the facade at call time (tests rebind them
there) and pass the run's own values. The executors in ``app.domains.evaluations.executors``
add the evaluation settings and the typed errors around them.
"""

from __future__ import annotations

from typing import Any

from app.domains.evaluations.executors.types import ExecutionTarget, QuestionLike
from app.workers.evaluation import facade
from app.workers.evaluation.question import EvaluationQuestionComputation
from app.workers.evaluation.target import RunContext

PIPELINE_LEGACY = "legacy"


async def run_legacy_rag(
    ctx: RunContext, question: QuestionLike, target: ExecutionTarget
) -> EvaluationQuestionComputation:
    computed: EvaluationQuestionComputation = await facade()._evaluate_question_pipeline_async(
        question_text=question.question,
        expected_answer=question.expected_answer,
        expected_document_id=question.expected_document_id,
        expected_page_number=question.expected_page_number,
        organization_id=ctx.owner_organization_id,
        config=ctx.run_config,
        llm_service=ctx.llm_service,
        index_version=target.index_version,
        prompt_template_content=ctx.prompt_template_content,
        prompt_template_metadata=ctx.prompt_template_metadata,
        resolved_profile=ctx.resolved_profile,
        retrieval_service=target.retrieval_service,
        offload_blocking=target.offload_blocking,
        db_lock=target.db_lock,
    )
    computed.details.setdefault("pipeline", PIPELINE_LEGACY)
    return computed


async def run_chat_pipeline(
    ctx: RunContext, question: QuestionLike, target: ExecutionTarget
) -> EvaluationQuestionComputation:
    del target  # the chat pipeline answers from the live index only
    assert ctx.pipeline_principal is not None
    arguments: dict[str, Any] = {
        "question_text": question.question,
        "expected_answer": question.expected_answer,
        "expected_document_id": question.expected_document_id,
        "expected_page_number": question.expected_page_number,
        "principal": ctx.pipeline_principal.principal,
        "evaluation_run_id": ctx.parsed_run_id,
        "usage_user_id": ctx.pipeline_principal.usage_user_id,
        "config": ctx.run_config,
        "request_id": ctx.request_id,
        "resolved_profile": ctx.resolved_profile,
    }
    computed: EvaluationQuestionComputation = await facade()._evaluate_question_chat_pipeline_async(
        **arguments
    )
    return computed
