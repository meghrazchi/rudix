from collections.abc import Awaitable, Callable, Mapping
from typing import Any
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.evaluations.run_creation import (
    IdempotencyRaceError,
    create_and_enqueue,
    ensure_can_start,
)
from app.application.evaluations.run_options import (
    IDEMPOTENCY_KEY,
    dry_run_response,
    replay_of,
    request_hash,
    resolve_run_options,
)
from app.auth.dependencies import ensure_document_ids_access
from app.auth.models import AuthenticatedPrincipal
from app.core.config import settings
from app.domains.admin.services.audit_service import AuditLogService
from app.domains.admin.services.chunking_profile_service import ChunkingProfileService
from app.domains.ai.providers.factory import default_chat_model_name
from app.domains.evaluations.repositories.evaluations import EvaluationRepository
from app.domains.evaluations.schemas.evaluations import RunEvaluationRequest, RunEvaluationResponse
from app.domains.evaluations.schemas.run_api import RunDryRunResponse
from app.domains.prompt_templates.services.prompt_template_service import PromptTemplateService
from app.domains.prompt_templates.services.rendering import PromptTemplateValidationError
from app.domains.quota.services.plan_enforcement_service import PlanEnforcementService
from app.models.enums import PromptTemplateKey

_chunking_profile_service = ChunkingProfileService()
_prompt_template_service = PromptTemplateService()


async def trigger_evaluation_workflow(
    *,
    request_id: str | None,
    payload: RunEvaluationRequest,
    principal: AuthenticatedPrincipal,
    organization_id: UUID,
    user_id: UUID | None,
    db_session: AsyncSession,
    evaluation_repository: EvaluationRepository,
    audit_log_service: AuditLogService,
    plan_enforcement_service: PlanEnforcementService,
    run_evaluation_task: Any,
    actor_metadata: Mapping[str, str] | None = None,
    idempotency_key: str | None = None,
    triggered_by: str | None = None,
    before_commit: Callable[[UUID], Awaitable[None]] | None = None,
) -> RunEvaluationResponse | RunDryRunResponse:
    """Create and enqueue an evaluation run.

    ``user_id`` is ``None`` for a caller that is not a user (a service account): the run and
    its audit rows then name no user, and ``actor_metadata`` identifies the credential.
    """
    actor = dict(actor_metadata or {})
    body_hash = request_hash(payload)
    if idempotency_key is not None and not payload.dry_run:
        replay = await replay_of(
            db_session,
            organization_id=organization_id,
            key=idempotency_key,
            body_hash=body_hash,
        )
        if replay is not None:
            return replay
    try:
        evaluation_set_id = UUID(payload.evaluation_set_id)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Evaluation set not found"
        ) from exc

    evaluation_set = await evaluation_repository.get_evaluation_set(
        db_session,
        evaluation_set_id=evaluation_set_id,
        organization_id=organization_id,
    )
    if evaluation_set is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Evaluation set not found"
        )

    selected_document_ids = await ensure_document_ids_access(
        document_ids=payload.config.selected_document_ids,
        principal=principal,
        db_session=db_session,
    )
    selected_document_ids_as_strings = [str(document_id) for document_id in selected_document_ids]

    normalized_comparison_targets: list[dict[str, object]] = []
    if payload.config.comparison_targets:
        for target in payload.config.comparison_targets:
            normalized_comparison_targets.append(
                await _chunking_profile_service.resolve_profile_target_for_evaluation(
                    db_session,
                    profile_id=target.chunking_profile_id,
                    inline_config=target.chunking_profile_config,
                    organization_id=organization_id,
                    label=target.label,
                )
            )
    elif (
        payload.config.chunking_profile_id is not None
        or payload.config.chunking_profile_config is not None
    ):
        normalized_comparison_targets.append(
            await _chunking_profile_service.resolve_profile_target_for_evaluation(
                db_session,
                profile_id=payload.config.chunking_profile_id,
                inline_config=payload.config.chunking_profile_config,
                organization_id=organization_id,
                label=payload.config.run_name,
            )
        )

    options = await resolve_run_options(
        db_session,
        organization_id=organization_id,
        evaluation_set=evaluation_set,
        config=payload.config,
        dry_run=payload.dry_run,
    )
    if not payload.dry_run:
        await ensure_can_start(
            db_session,
            organization_id=organization_id,
            evaluation_set_id=evaluation_set_id,
            evaluation_repository=evaluation_repository,
            plan_enforcement_service=plan_enforcement_service,
        )

    try:
        prompt_version = await _prompt_template_service.resolve_active_version(
            db_session,
            organization_id=organization_id,
            template_key=PromptTemplateKey.answer_generation.value,
        )
    except PromptTemplateValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Answer prompt template is unavailable",
        ) from exc

    config_payload: dict[str, object] = {
        "run_name": payload.config.run_name,
        "top_k": payload.config.top_k
        if payload.config.top_k is not None
        else settings.retrieval_final_top_k,
        "rerank": payload.config.rerank,
        "model_name": payload.config.model_name or default_chat_model_name(),
        "selected_document_ids": selected_document_ids_as_strings,
        "metric_options": dict(payload.config.metric_options),
        "comparison_targets": normalized_comparison_targets,
        "regression_thresholds": (
            payload.config.regression_thresholds.model_dump(exclude_none=True)
            if payload.config.regression_thresholds is not None
            else None
        ),
        # R12-11: the pipeline is fixed when the run is created, so the stored run says it.
        "pipeline": payload.config.pipeline or settings.evaluation_pipeline_default,
        "cache_mode": payload.config.cache_mode or "cold",
        "setting_overrides": dict(payload.config.setting_overrides),
        "prompt_template": {
            "key": PromptTemplateKey.answer_generation.value,
            "version_number": prompt_version.version_number,
            "version_id": str(prompt_version.id),
        },
    }
    config_payload.update(options.config_patch)
    if len(normalized_comparison_targets) == 1:
        single_target = normalized_comparison_targets[0]
        config_payload["chunking_profile_id"] = single_target.get("chunking_profile_id")
        config_payload["chunking_profile_config"] = single_target.get("chunking_profile_config")
        config_payload["chunking_strategy"] = single_target.get("chunking_strategy")
        config_payload["profile_version"] = single_target.get("profile_version")

    if payload.dry_run:
        return await dry_run_response(
            db_session,
            organization_id=organization_id,
            user_id=user_id,
            evaluation_set=evaluation_set,
            config_payload=config_payload,
            options=options,
        )
    if idempotency_key is not None:
        config_payload[IDEMPOTENCY_KEY] = {"request_hash": body_hash}

    try:
        evaluation_run = await create_and_enqueue(
            db_session,
            organization_id=organization_id,
            user_id=user_id,
            evaluation_set_id=evaluation_set_id,
            config_payload=config_payload,
            prompt_template_version_id=prompt_version.id,
            dataset_version_id=options.dataset_version_id,
            idempotency_key=idempotency_key,
            triggered_by=triggered_by,
            before_commit=before_commit,
            actor=actor,
            request_id=request_id,
            evaluation_repository=evaluation_repository,
            audit_log_service=audit_log_service,
            plan_enforcement_service=plan_enforcement_service,
            run_evaluation_task=run_evaluation_task,
            audit_metadata={
                "evaluation_set_id": str(evaluation_set_id),
                "top_k": config_payload["top_k"],
                "rerank": config_payload["rerank"],
                "selected_document_count": len(selected_document_ids_as_strings),
                "comparison_target_count": len(normalized_comparison_targets),
                "chunking_strategy": config_payload.get("chunking_strategy"),
                "pipeline": config_payload["pipeline"],
                "cache_mode": config_payload["cache_mode"],
                "setting_override_keys": sorted(payload.config.setting_overrides),
                "prompt_template_key": PromptTemplateKey.answer_generation.value,
                "prompt_template_version": prompt_version.version_number,
            },
        )
    except IdempotencyRaceError as exc:
        replay = await replay_of(
            db_session,
            organization_id=organization_id,
            key=str(idempotency_key),
            body_hash=body_hash,
        )
        if replay is None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Evaluation run could not be created; retry the request",
            ) from exc
        return replay
    return RunEvaluationResponse(
        evaluation_run_id=str(evaluation_run.id),
        status="queued",
    )
