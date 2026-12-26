"""The rubric judge of run engine v2 (R18-06): one config per run, judged after execution.

The executor runs with its inline judge off; the item is then judged here. Judged scores
replace the flat faithfulness and relevance of the item (None when the judge failed: a
heuristic is never passed off as a judged number), the heuristic ones stay under
``heuristic_scores``, and ``score_source`` says which is which.
"""

from __future__ import annotations

import asyncio
from dataclasses import replace
from typing import Any

from app.db.tenant_context import tenant_context_scope
from app.domains.ai.profile.schemas import TaskType
from app.domains.ai.profile.service import resolve_task_profile
from app.domains.evaluations.executors.base import execution_scope
from app.domains.evaluations.executors.registry import run_executor_name, settings_for_item
from app.domains.evaluations.executors.types import EXECUTOR_CHAT_PIPELINE
from app.domains.evaluations.judge import (
    METHOD_JUDGE,
    METRIC_CORRECTNESS,
    METRIC_FAITHFULNESS,
    METRIC_RELEVANCE,
)
from app.domains.evaluations.judge.config import JudgeConfig, resolve_judge_config
from app.domains.evaluations.judge.rubrics import RUBRICS, JudgeInput
from app.domains.evaluations.judge.service import CacheWrite, judge_item
from app.domains.evaluations.repositories.judge import JudgeRepository
from app.domains.evaluations.repositories.run_control import (
    RunControlRepository,
    engine_state_of,
)
from app.models.evaluation import EvaluationQuestion
from app.workers.evaluation import facade
from app.workers.evaluation.engine.targets import is_agent_run
from app.workers.evaluation.question import EvaluationQuestionComputation
from app.workers.evaluation.target import RunContext

_control = RunControlRepository()
_repo = JudgeRepository()
# Metric of the judge -> flat score column it replaces.
_FLAT = {
    METRIC_FAITHFULNESS: "faithfulness_score",
    METRIC_RELEVANCE: "answer_relevance_score",
}


def judge_metrics_of(ctx: RunContext) -> tuple[str, ...]:
    options = ctx.run_config.metric_options
    return tuple(
        metric
        for metric, enabled in (
            (METRIC_FAITHFULNESS, options.faithfulness_enabled),
            (METRIC_CORRECTNESS, ctx.run_config.judge_correctness),
            (METRIC_RELEVANCE, options.answer_relevance_enabled),
        )
        if enabled
    )


async def prepare_judge(ctx: RunContext) -> JudgeConfig | None:
    """The judge stored at plan time, else the one the profiles resolve to now."""
    if not judge_metrics_of(ctx) or is_agent_run(ctx):
        return None
    org = ctx.owner_organization_id
    async with facade().SessionLocal() as session:
        run = await _control.get(session, organization_id=org, run_id=ctx.parsed_run_id)
        stored = engine_state_of(run).get("judge") if run is not None else None
        if isinstance(stored, dict):
            return JudgeConfig.from_state(stored)
        answering = ctx.resolved_profile
        if run_executor_name(ctx) == EXECUTOR_CHAT_PIPELINE:
            answering = await resolve_task_profile(
                session, organization_id=org, task_type=TaskType.chat
            )
        return await resolve_judge_config(
            session,
            organization_id=org,
            evaluation_profile=ctx.resolved_profile,
            answer_model=(answering.provider_type, answering.base_model) if answering else None,
            run_model=ctx.run_config.metric_options.judge_model_name,
        )


def without_inline_judge(ctx: RunContext) -> RunContext:
    options = replace(
        ctx.run_config.metric_options,
        faithfulness_enabled=False,
        answer_relevance_enabled=False,
    )
    return replace(ctx, run_config=replace(ctx.run_config, metric_options=options))


async def judge_computation(
    ctx: RunContext,
    semaphore: asyncio.Semaphore | None,
    question: EvaluationQuestion,
    computed: EvaluationQuestionComputation,
    *,
    trial: int = 0,
) -> tuple[EvaluationQuestionComputation, list[CacheWrite]]:
    """Judge one answered item. A refusal (not found) is not judged."""
    config: JudgeConfig = ctx.judge
    details = dict(computed.details)
    details["metric_options"] = ctx.run_config.metric_options.as_dict()
    heuristic = {
        "faithfulness_score": computed.faithfulness_score,
        "answer_relevance_score": computed.answer_relevance_score,
    }
    if details.get("not_found"):
        details["score_source"] = dict.fromkeys(heuristic, "heuristic")
        return replace(computed, details=details), []
    org = ctx.owner_organization_id
    facts = getattr(question, "required_facts", None)
    data = JudgeInput(
        question=question.question,
        answer=computed.generated_answer,
        expected_answer=question.expected_answer,
        required_facts=tuple(f for f in facts or () if isinstance(f, str)),
        contexts=tuple(chunk.text for chunk in computed.context_chunks),
    )

    async def lookup(digests: Any) -> dict[str, dict[str, Any]]:
        async with facade().SessionLocal() as session:
            return await _repo.cached(session, organization_id=org, digests=digests)

    metrics_wanted = judge_metrics_of(ctx)
    with tenant_context_scope(org), execution_scope(settings_for_item(ctx, trial=trial)):
        judgement = await judge_item(
            config,
            data,
            metrics_wanted,
            organization_id=org,
            provider_factory=facade().default_provider_factory,
            semaphore=semaphore or asyncio.Semaphore(1),
            cache_lookup=lookup,
        )

    flat: dict[str, float | None] = dict(heuristic)
    source = dict.fromkeys(heuristic, "heuristic")
    for metric, column in _FLAT.items():
        verdict = judgement.verdicts.get(metric)
        if verdict is None:
            continue
        flat[column] = verdict.score
        source[column] = METHOD_JUDGE if verdict.score is not None else "judge_error"
    details["heuristic_scores"] = heuristic
    details["score_source"] = source
    details["judge"] = {
        "provider": config.provider,
        "model": config.model,
        "prompt_version": config.prompt_version,
        "same_model_as_answer": config.same_model_as_answer,
        "metrics": {
            name: {
                **verdict.payload(),
                "error": verdict.error_code,
                "cached": verdict.cached,
                "rubric_version": RUBRICS[name].version,
            }
            for name, verdict in judgement.verdicts.items()
        },
    }
    errors = [v.error_code for v in judgement.verdicts.values() if v.error_code]
    metrics = replace(
        computed.metrics,
        faithfulness_score=flat["faithfulness_score"],
        answer_relevance_score=flat["answer_relevance_score"],
        judge_used=any(v.score is not None for v in judgement.verdicts.values()),
        judge_provider=config.provider,
        judge_error=errors[0] if errors else None,
    )
    details["metrics"] = metrics.as_dict()
    return (
        replace(
            computed,
            metrics=metrics,
            faithfulness_score=flat["faithfulness_score"],
            answer_relevance_score=flat["answer_relevance_score"],
            details=details,
        ),
        judgement.cache_writes,
    )
