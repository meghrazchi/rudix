"""Agent-task evaluation: run each task through the real agent loop (1.3.0, R13-08).

An evaluation set whose ``scope.dataset_type`` is ``agent_task`` is evaluated here instead
of by the question pipelines. Every question is one task: its text is the objective and the
question, ``metadata.agent_task`` holds the expectations (``AgentTaskSpec``). The task runs
through ``AgentRuntime.execute`` in the evaluation transport
(``app.application.agents.evaluation_transport``: side-effect tools stubbed, no external
MCP servers), as the run's principal: the user who started the run, with their current
role. Agent runs need a user (they are stored like any agent run), so a run started by a
service account fails up front, and so does any agent-task run while agentic mode is off
(``FEATURE_ENABLE_AGENTS=false``): the kill switch holds for evaluation as for the API.

The task's ``max_steps`` is both a scoring ceiling and the run's step budget (never above
the deployment's ``AGENT_MAX_STEPS``): a task that reaches it stops as ``budget_exceeded``
instead of spending the deployment budget. ``max_tokens`` is a scoring ceiling only; the
run's tokens and cost stay capped by the deployment's agent run budget.
Evaluation-driven runs are bounded by the evaluation rate limit and quota, not the
organization's ``agent_runs`` quota.

The run applies ``AGENT_RUNTIME_MODE=tool_loop`` for its duration (``run.py``), so the loop
is measured whatever the deployment default is; an organization whose agentic provider has
no native tool calling falls back to ``plan`` as it would for a user, and the summary says
so (``agent_runtime_engines``).

Tasks run one after another, each in its own session. A task whose spec is invalid or whose
run raises is a failed question with a safe error code only; the run goes on. Each result
stores the agent score, the tools called, and the agent run ID (never tool arguments or
results); the summary holds the standard metrics plus the ``agent_*`` keys
(``agent_task_metrics``).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from time import perf_counter
from typing import Any

from pydantic import ValidationError

from app.application.agents.evaluation_transport import evaluation_runtime, run_agent_task
from app.core.config import settings
from app.core.logging import log_evaluation_event
from app.db.tenant_context import tenant_context_scope
from app.domains.agents.schemas import AgentBudgetConfig, AgentRuntimeRequest
from app.domains.agents.services.runtime import AgentRuntime
from app.domains.agents.services.runtime_context import resolve_budget
from app.domains.evaluations.schemas.agent_task import AgentTaskSpec, agent_task_spec
from app.domains.evaluations.services.agent_task_metrics import (
    AgentTaskObservation,
    AgentTaskScore,
    score_agent_task,
    summarize_agent_tasks,
)
from app.domains.evaluations.services.evaluation_metrics_service import (
    EvaluationQuestionMetrics,
)
from app.models.evaluation import EvaluationQuestion
from app.workers.base_task import PermanentTaskError
from app.workers.evaluation import facade
from app.workers.evaluation.principal import EvaluationPrincipal
from app.workers.evaluation.question import EvaluationQuestionComputation
from app.workers.evaluation.target import RunContext, TargetOutcome, _persist_result

AGENT_TASK_LABEL = "agent_task"
PIPELINE_AGENT = "agent"
ERROR_INVALID_SPEC = "invalid_agent_task"
ERROR_RUN_FAILED = "agent_run_failed"
OBJECTIVE_MAX_CHARS = 4000


@dataclass
class AgentTaskDeps:
    """Read at call time, so tests substitute the runtime (scripted provider, tools)."""

    runtime_factory: Callable[[], AgentRuntime] = evaluation_runtime


deps = AgentTaskDeps()


def require_user_principal(principal: EvaluationPrincipal | None) -> EvaluationPrincipal:
    """Agent runs are stored for a user: a run without one cannot evaluate agent tasks."""
    if principal is None or principal.usage_user_id is None:
        raise PermanentTaskError("Agent-task evaluation runs must be started by a user")
    return principal


def require_agents_enabled() -> None:
    """Agent-task runs honour the ``FEATURE_ENABLE_AGENTS`` kill switch like the agent API."""
    if not settings.feature_enable_agents:
        raise PermanentTaskError("Agent-task evaluation needs agentic mode to be enabled")


def _budget(spec: AgentTaskSpec) -> AgentBudgetConfig | None:
    """The task's ``max_steps`` as the run's step budget, never above the deployment's
    limits (the runtime caps a requested budget at them again). ``max_tokens`` stays a
    scoring ceiling: the run's token cap is checked on pessimistic pre-call estimates, so
    it would stop a task well below a realistic ceiling."""
    if spec.max_steps is None:
        return None
    limits = resolve_budget(None, tool_loop=True)
    return limits.model_copy(update={"max_steps": min(spec.max_steps, limits.max_steps)})


def _request(question: EvaluationQuestion, spec: AgentTaskSpec, run_id: str) -> AgentRuntimeRequest:
    text = question.question[:OBJECTIVE_MAX_CHARS]
    return AgentRuntimeRequest(
        objective=text,
        question=text,
        document_ids=[str(document_id) for document_id in spec.document_ids],
        budget=_budget(spec),
        metadata={"evaluation_run_id": run_id, "evaluation_question_id": str(question.id)},
    )


def _metrics(
    ctx: RunContext,
    question: EvaluationQuestion,
    observation: AgentTaskObservation,
    score: AgentTaskScore,
) -> EvaluationQuestionMetrics:
    return facade()._evaluation_metrics_service.score_question(
        expected_document_id=question.expected_document_id,
        expected_page_number=question.expected_page_number,
        expected_answer=question.expected_answer,
        generated_answer=observation.answer,
        not_found=observation.not_found,
        retrieved_chunks=[],
        selected_chunk_count=len(observation.citations),
        citation_count=len(observation.citations),
        citation_accuracy_score=score.citation_accuracy,
        latency_ms=observation.latency_ms,
        cost_usd=observation.cost_usd,
        token_input_count=observation.input_tokens,
        token_output_count=observation.output_tokens,
        options=ctx.run_config.metric_options,
    )


def _computation(
    ctx: RunContext,
    question: EvaluationQuestion,
    observation: AgentTaskObservation,
    score: AgentTaskScore,
) -> EvaluationQuestionComputation:
    metrics = _metrics(ctx, question, observation, score)
    details: dict[str, Any] = {
        "status": "completed",
        "pipeline": PIPELINE_AGENT,
        "question": question.question,
        "agent_run_id": observation.run_id,
        "agent_run_status": observation.status,
        "agent_error_code": observation.error_code,
        "runtime_engine": observation.runtime_engine,
        "budget_reached": observation.budget_reached,
        "tools_called": list(observation.tools_called),
        "not_found": observation.not_found,
        "citations": [
            {"document_id": document_id, "chunk_id": chunk_id}
            for document_id, chunk_id in observation.citations
        ],
        "token_cached_count": observation.cached_tokens,
        "agent_score": score.as_dict(),
        "metrics": metrics.as_dict(),
    }
    return EvaluationQuestionComputation(
        generated_answer=observation.answer,
        retrieval_score=None,
        faithfulness_score=metrics.faithfulness_score,
        citation_accuracy_score=metrics.citation_accuracy_score,
        answer_relevance_score=metrics.answer_relevance_score,
        metrics=metrics,
        latency_ms=observation.latency_ms,
        details=details,
    )


def _failed(
    ctx: RunContext, question: EvaluationQuestion, error_code: str, started: float
) -> EvaluationQuestionComputation:
    latency_ms = int((perf_counter() - started) * 1000)
    observation = AgentTaskObservation(status="failed", not_found=True, latency_ms=latency_ms)
    metrics = facade()._evaluation_metrics_service.score_question(
        expected_document_id=question.expected_document_id,
        expected_page_number=question.expected_page_number,
        expected_answer=question.expected_answer,
        generated_answer="",
        not_found=observation.not_found,
        retrieved_chunks=[],
        selected_chunk_count=0,
        citation_count=0,
        citation_accuracy_score=None,
        latency_ms=latency_ms,
        cost_usd=0.0,
        token_input_count=0,
        token_output_count=0,
        options=ctx.run_config.metric_options,
        judge_error=error_code,
    )
    return EvaluationQuestionComputation(
        generated_answer="",
        retrieval_score=None,
        faithfulness_score=None,
        citation_accuracy_score=None,
        answer_relevance_score=None,
        metrics=metrics,
        latency_ms=latency_ms,
        details={
            "status": "failed",
            "pipeline": PIPELINE_AGENT,
            "question": question.question,
            "error_type": error_code,
            "metrics": metrics.as_dict(),
        },
    )


@dataclass
class _TaskOutcome:
    computed: EvaluationQuestionComputation
    observation: AgentTaskObservation | None = None
    score: AgentTaskScore | None = None


async def _evaluate_task(
    ctx: RunContext, principal: EvaluationPrincipal, question: EvaluationQuestion
) -> _TaskOutcome:
    started = perf_counter()
    common: dict[str, Any] = {
        "organization_id": ctx.log_organization_id,
        "user_id": ctx.user_id,
        "job_id": ctx.evaluation_run_id,
        "request_id": ctx.request_id,
        "question_id": str(question.id),
    }
    try:
        spec = agent_task_spec(question.metadata_json)
    except ValidationError:
        log_evaluation_event(event="evaluation.question.failed", error=ERROR_INVALID_SPEC, **common)
        return _TaskOutcome(computed=_failed(ctx, question, ERROR_INVALID_SPEC, started))
    try:
        with tenant_context_scope(ctx.owner_organization_id):
            observation = await run_agent_task(
                runtime=deps.runtime_factory(),
                session_factory=facade().SessionLocal,
                principal=principal.principal,
                request=_request(question, spec, ctx.evaluation_run_id),
                organization_id=ctx.owner_organization_id,
                request_id=ctx.request_id,
            )
    except Exception as exc:
        log_evaluation_event(
            event="evaluation.question.failed",
            error=ERROR_RUN_FAILED,
            error_type=exc.__class__.__name__,
            **common,
        )
        return _TaskOutcome(computed=_failed(ctx, question, ERROR_RUN_FAILED, started))
    score = score_agent_task(spec, observation)
    log_evaluation_event(
        event="evaluation.question.completed",
        not_found=observation.not_found,
        agent_task_success=score.success,
        **common,
    )
    return _TaskOutcome(
        computed=_computation(ctx, question, observation, score),
        observation=observation,
        score=score,
    )


async def evaluate_agent_tasks(ctx: RunContext) -> TargetOutcome:
    """Run every task of the set, persist each result, and summarize the run."""
    require_agents_enabled()
    principal = require_user_principal(ctx.pipeline_principal)
    outcomes: list[_TaskOutcome] = []
    for question in ctx.questions:
        outcome = await _evaluate_task(ctx, principal, question)
        await _persist_result(ctx, question, outcome.computed)
        outcomes.append(outcome)
    scored = [
        (item.score, item.observation, item.computed.metrics)
        for item in outcomes
        if item.score is not None and item.observation is not None
    ]
    success_count = len(scored)
    failure_count = len(outcomes) - success_count
    summary = facade()._evaluation_metrics_service.summarize_run(
        metrics=[metrics for _score, _observation, metrics in scored],
        total_questions=len(ctx.questions),
        success_count=success_count,
        failure_count=failure_count,
    )
    summary["label"] = AGENT_TASK_LABEL
    summary.update(
        summarize_agent_tasks(
            [score for score, _observation, _metrics in scored],
            [observation for _score, observation, _metrics in scored],
            failed_count=failure_count,
        )
    )
    return TargetOutcome(
        summary=summary,
        question_scores={
            str(question.id): (1.0 if item.score is not None and item.score.success else 0.0)
            for question, item in zip(ctx.questions, outcomes, strict=True)
        },
        success_count=success_count,
        failure_count=failure_count,
    )
