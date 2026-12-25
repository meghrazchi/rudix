"""The engine v2 options of a new run, idempotent replay and the dry run (R18-09)."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.domains.admin.services.feature_flag_service import FeatureFlagService
from app.domains.ai.pricing import is_priced
from app.domains.ai.profile.schemas import TaskType
from app.domains.ai.profile.service import resolve_task_profile
from app.domains.evaluations.executors.types import (
    EXECUTOR_AGENT_TASK,
    EXECUTOR_CHAT_PIPELINE,
)
from app.domains.evaluations.judge.config import resolve_judge_config
from app.domains.evaluations.question_rules import snapshot_questions
from app.domains.evaluations.repositories.run_control import ENGINE_KEY, ENGINE_V2
from app.domains.evaluations.schemas.agent_task import (
    DATASET_TYPE_AGENT_TASK,
    dataset_type_of,
)
from app.domains.evaluations.schemas.evaluations import (
    EvaluationRunConfig,
    RunEvaluationRequest,
    RunEvaluationResponse,
)
from app.domains.evaluations.schemas.run_api import RunDryRunJudge, RunDryRunResponse
from app.domains.evaluations.services.evaluation_metrics_service import EvaluationMetricsService
from app.domains.evaluations.services.run_estimate import estimate_run
from app.models.evaluation import (
    EvaluationDatasetVersion,
    EvaluationQuestion,
    EvaluationRun,
    EvaluationSet,
)
from app.workers.base_task import PermanentTaskError
from app.workers.evaluation.config import _parse_run_config
from app.workers.evaluation.engine.dataset import resolve_pinned_dataset
from app.workers.evaluation.engine.selection import FLAG_NAME

IDEMPOTENCY_KEY = "idempotency"
_flags = FeatureFlagService()


@dataclass(frozen=True)
class RunOptions:
    engine_v2: bool
    config_patch: dict[str, Any]
    dataset_version_id: UUID | None = None


def unprocessable(code: str, message: str) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        detail={"code": code, "message": message},
    )


def request_hash(payload: RunEvaluationRequest) -> str:
    raw = json.dumps(payload.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


async def replay_of(
    session: AsyncSession, *, organization_id: UUID, key: str, body_hash: str
) -> RunEvaluationResponse | None:
    """The run this key already created; ``409`` when it was for another body."""
    run = (
        await session.execute(
            select(EvaluationRun).where(
                EvaluationRun.organization_id == organization_id,
                EvaluationRun.idempotency_key == key,
            )
        )
    ).scalar_one_or_none()
    if run is None:
        return None
    stored = (run.config or {}).get(IDEMPOTENCY_KEY) or {}
    if stored.get("request_hash") != body_hash:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "idempotency_key_reused",
                "message": "This Idempotency-Key was used with a different request",
            },
        )
    return RunEvaluationResponse(evaluation_run_id=str(run.id), replayed=True)


async def engine_v2_enabled(session: AsyncSession, organization_id: UUID) -> bool:
    return await _flags.is_enabled(session, organization_id=organization_id, flag_name=FLAG_NAME)


async def pinned_version(
    session: AsyncSession,
    *,
    evaluation_set_id: UUID,
    version_number: int | None = None,
    version_id: UUID | None = None,
) -> UUID:
    """The id of a published version a new run can be pinned to."""
    query = select(EvaluationDatasetVersion).where(
        EvaluationDatasetVersion.evaluation_set_id == evaluation_set_id
    )
    if version_id is not None:
        query = query.where(EvaluationDatasetVersion.id == version_id)
    else:
        query = query.where(EvaluationDatasetVersion.version_number == version_number)
    version = (await session.execute(query)).scalar_one_or_none()
    if version is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Dataset version not found"
        )
    entries = snapshot_questions(version.snapshot)
    if entries is None:
        raise unprocessable(
            "dataset_snapshot_unavailable", "This version holds no questions; publish again"
        )
    live = {
        str(value)
        for value in (
            await session.execute(
                select(EvaluationQuestion.id).where(
                    EvaluationQuestion.evaluation_set_id == evaluation_set_id
                )
            )
        ).scalars()
    }
    if any(str(entry.get("id")) not in live for entry in entries):
        raise unprocessable(
            "dataset_snapshot_unavailable", "Questions of this version were deleted since"
        )
    return version.id


async def _require_priced_models(
    session: AsyncSession, *, organization_id: UUID, config: EvaluationRunConfig
) -> None:
    """A cost limit on a model without a price would never trigger; a token limit still does."""
    if settings.evaluation_max_run_tokens is not None:
        return
    profile = await resolve_task_profile(
        session, organization_id=organization_id, task_type=TaskType.evaluations
    )
    answering = profile
    if config.executor == EXECUTOR_CHAT_PIPELINE:
        answering = await resolve_task_profile(
            session, organization_id=organization_id, task_type=TaskType.chat
        )
    models = [(answering.provider_type, answering.base_model)]
    options = EvaluationMetricsService.parse_metric_options(dict(config.metric_options))
    if (
        options.faithfulness_enabled
        or options.answer_relevance_enabled
        or config.metric_options.get("correctness") is True
    ):
        judge = await resolve_judge_config(
            session,
            organization_id=organization_id,
            evaluation_profile=profile,
            run_model=options.judge_model_name,
        )
        models.append((judge.provider, judge.model))
    if not all(is_priced(*model) for model in models):
        raise unprocessable(
            "cost_limit_unpriced_model",
            "max_cost_usd cannot be enforced: a model of this run has no configured price",
        )


async def resolve_run_options(
    session: AsyncSession,
    *,
    organization_id: UUID,
    evaluation_set: EvaluationSet,
    config: EvaluationRunConfig,
    dry_run: bool,
) -> RunOptions:
    engine_v2 = await engine_v2_enabled(session, organization_id)
    patch: dict[str, Any] = {
        name: value
        for name, value in (
            ("trials", config.trials if config.trials and config.trials > 1 else None),
            ("executor", config.executor),
            ("split", config.split),
            ("max_cost_usd", config.max_cost_usd),
            ("allow_draft", config.allow_draft or None),
        )
        if value is not None
    }
    if not engine_v2 and not dry_run and (patch or config.dataset_version is not None):
        raise unprocessable(
            "requires_run_engine_v2", "These options need the evaluation run engine v2"
        )
    agent_set = dataset_type_of(evaluation_set.scope_json) == DATASET_TYPE_AGENT_TASK
    if config.executor is not None and (config.executor == EXECUTOR_AGENT_TASK) != agent_set:
        raise unprocessable("executor_not_allowed", "The executor does not fit this dataset type")
    if config.max_cost_usd is not None:
        await _require_priced_models(session, organization_id=organization_id, config=config)
    reingests = config.chunking_profile_id is not None or (
        config.chunking_profile_config is not None
        or any(t.chunking_profile_config is not None for t in config.comparison_targets)
    )
    if config.executor == EXECUTOR_CHAT_PIPELINE and reingests:
        raise unprocessable(
            "executor_not_allowed", "The chat pipeline cannot run re-ingested targets"
        )
    version_id = None
    if config.dataset_version is not None:
        version_id = await pinned_version(
            session,
            evaluation_set_id=evaluation_set.id,
            version_number=config.dataset_version,
        )
    if engine_v2:
        # Fixed now, so a flag change before the first delivery cannot drop the options.
        patch[ENGINE_KEY] = ENGINE_V2
    return RunOptions(engine_v2=engine_v2, config_patch=patch, dataset_version_id=version_id)


async def dry_run_response(
    session: AsyncSession,
    *,
    organization_id: UUID,
    user_id: UUID | None,
    evaluation_set: EvaluationSet,
    config_payload: dict[str, Any],
    options: RunOptions,
) -> RunDryRunResponse:
    """What the run would measure and roughly cost. Nothing is written."""
    try:
        run_config = _parse_run_config(config_payload)
    except PermanentTaskError as exc:
        raise unprocessable("invalid_run_config", str(exc)) from exc
    live = list(
        (
            await session.execute(
                select(EvaluationQuestion)
                .where(EvaluationQuestion.evaluation_set_id == evaluation_set.id)
                .limit(settings.evaluation_max_snapshot_questions)
            )
        ).scalars()
    )
    pinned = await resolve_pinned_dataset(
        session,
        evaluation_set=evaluation_set,
        run_config=run_config,
        pinned_version_id=options.dataset_version_id,
        live_questions=live,
    )
    if pinned.rejection is not None:
        raise unprocessable(pinned.rejection, "The dataset cannot be run as requested")
    items = len(pinned.questions) * max(1, len(run_config.comparison_targets)) * run_config.trials
    profile = await resolve_task_profile(
        session, organization_id=organization_id, task_type=TaskType.evaluations
    )
    judge = None
    metric_options = run_config.metric_options
    if options.engine_v2 and (
        metric_options.faithfulness_enabled
        or metric_options.answer_relevance_enabled
        or run_config.judge_correctness
    ):
        judge = await resolve_judge_config(
            session,
            organization_id=organization_id,
            evaluation_profile=profile,
            run_model=metric_options.judge_model_name,
        )
    estimate = await estimate_run(
        session,
        organization_id=organization_id,
        evaluation_set_id=evaluation_set.id,
        items=items,
        answer_model=(profile.provider_type, profile.base_model),
        judge_model=(judge.provider, judge.model) if judge else None,
        judge_correctness=run_config.judge_correctness,
    )
    limits = (settings.evaluation_max_run_cost_usd, run_config.max_cost_usd)
    return RunDryRunResponse(
        items=items,
        questions=len(pinned.questions),
        dataset_version=pinned.version_number,
        draft=pinned.draft,
        engine_v2=options.engine_v2,
        within_item_limit=items <= settings.evaluation_max_items_per_run,
        max_cost_usd=min((v for v in limits if v is not None), default=None),
        estimate=estimate,
        judge=(
            RunDryRunJudge(
                provider=judge.provider,
                model=judge.model,
                same_model_as_answer=judge.same_model_as_answer,
                blocked=judge.blocked_code is not None,
            )
            if judge
            else None
        ),
    )
