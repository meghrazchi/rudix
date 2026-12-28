"""Guards and the create-and-enqueue step shared by new runs, re-runs and schedules."""

from collections.abc import Awaitable, Callable, Mapping
from typing import Any
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.logging import log_evaluation_event
from app.domains.admin.services.audit_service import AuditLogService
from app.domains.evaluations.repositories.evaluations import EvaluationRepository
from app.domains.evaluations.repositories.run_control import ENGINE_KEY, ENGINE_V2
from app.domains.quota.schemas.quota_schemas import QuotaType
from app.domains.quota.services.plan_enforcement_service import PlanEnforcementService
from app.models.evaluation import EvaluationRun
from app.workers.dispatch import enqueue


class IdempotencyRaceError(Exception):
    """Another request created the run of this idempotency key at the same moment."""


async def _safe_commit_audit_only(db_session: AsyncSession, *, wrote_audit: bool) -> None:
    if not wrote_audit:
        return
    try:
        await db_session.commit()
    except Exception:
        await db_session.rollback()


async def ensure_can_start(
    db_session: AsyncSession,
    *,
    organization_id: UUID,
    evaluation_set_id: UUID,
    evaluation_repository: EvaluationRepository,
    plan_enforcement_service: PlanEnforcementService,
) -> None:
    """One active run per dataset (when configured) and the evaluation quota."""
    if settings.evaluation_prevent_duplicate_active_runs:
        active_runs = await evaluation_repository.count_active_runs_for_set(
            db_session,
            evaluation_set_id=evaluation_set_id,
        )
        if active_runs > 0:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="An evaluation run is already active for this evaluation set",
            )

    await plan_enforcement_service.ensure_within_limit(
        db_session,
        organization_id=organization_id,
        quota_type=QuotaType.evaluations,
        requested_amount=1,
        resource="evaluation runs",
        guidance="Upgrade your plan or reduce evaluation usage.",
    )


async def create_and_enqueue(
    db_session: AsyncSession,
    *,
    organization_id: UUID,
    user_id: UUID | None,
    evaluation_set_id: UUID,
    config_payload: dict[str, Any],
    prompt_template_version_id: UUID | None,
    audit_metadata: Mapping[str, Any],
    actor: Mapping[str, str],
    request_id: str | None,
    evaluation_repository: EvaluationRepository,
    audit_log_service: AuditLogService,
    plan_enforcement_service: PlanEnforcementService,
    run_evaluation_task: Any,
    dataset_version_id: UUID | None = None,
    parent_run_id: UUID | None = None,
    idempotency_key: str | None = None,
    triggered_by: str | None = None,
    before_commit: Callable[[UUID], Awaitable[None]] | None = None,
) -> EvaluationRun:
    """Store the run with its audit row and usage, commit, then enqueue it.

    A broker failure leaves the run ``failed`` and answers ``503``."""
    log_user_id = str(user_id) if user_id is not None else None
    if config_payload.get(ENGINE_KEY) == ENGINE_V2:
        # Recovery re-enqueues from these if the first message is lost: without the user the
        # worker would fall back to the machine principal.
        submitter = {"user_id": log_user_id, "request_id": request_id}
        config_payload = {
            **config_payload,
            "engine_state": {name: value for name, value in submitter.items() if value},
        }
    evaluation_run = await evaluation_repository.create_evaluation_run(
        db_session,
        evaluation_set_id=evaluation_set_id,
        organization_id=organization_id,
        config=config_payload,
        prompt_template_version_id=prompt_template_version_id,
    )
    evaluation_run.dataset_version_id = dataset_version_id
    evaluation_run.parent_run_id = parent_run_id
    evaluation_run.idempotency_key = idempotency_key
    if triggered_by is not None:
        evaluation_run.triggered_by = triggered_by
    try:
        await db_session.flush()
    except IntegrityError as exc:
        if idempotency_key is None:
            raise
        await db_session.rollback()
        raise IdempotencyRaceError from exc
    await audit_log_service.record(
        db_session,
        organization_id=organization_id,
        user_id=user_id,
        action="evaluation.run.requested",
        resource_type="evaluation_run",
        resource_id=evaluation_run.id,
        request_id=request_id,
        metadata={**audit_metadata, "status_code": status.HTTP_202_ACCEPTED, **actor},
    )
    await plan_enforcement_service.record_usage(
        db_session,
        organization_id=organization_id,
        quota_type=QuotaType.evaluations,
        amount=1,
    )
    if before_commit is not None:
        await before_commit(evaluation_run.id)
    await db_session.commit()
    await db_session.refresh(evaluation_run)
    await enqueue_evaluation(
        db_session,
        run_id=evaluation_run.id,
        organization_id=organization_id,
        user_id=user_id,
        actor=actor,
        request_id=request_id,
        evaluation_repository=evaluation_repository,
        audit_log_service=audit_log_service,
        run_evaluation_task=run_evaluation_task,
    )
    log_evaluation_event(
        event="evaluation.run.queued",
        organization_id=str(organization_id),
        user_id=log_user_id,
        job_id=str(evaluation_run.id),
        status_code=status.HTTP_202_ACCEPTED,
    )
    return evaluation_run


async def enqueue_evaluation(
    db_session: AsyncSession,
    *,
    run_id: UUID,
    organization_id: UUID,
    user_id: UUID | None,
    actor: Mapping[str, str],
    request_id: str | None,
    evaluation_repository: EvaluationRepository,
    audit_log_service: AuditLogService,
    run_evaluation_task: Any,
) -> None:
    """Enqueue a committed queued run; on a broker failure the run is failed (``503``)."""
    log_user_id = str(user_id) if user_id is not None else None
    try:
        task_result = await enqueue(
            run_evaluation_task,
            str(run_id),
            request_id=request_id,
            organization_id=str(organization_id),
            user_id=log_user_id,
        )
    except Exception as exc:
        _ = await evaluation_repository.update_evaluation_run_status(
            db_session,
            evaluation_run_id=run_id,
            status="failed",
            mark_completed=True,
        )
        await audit_log_service.record(
            db_session,
            organization_id=organization_id,
            user_id=user_id,
            action="evaluation.run.enqueue_failed",
            resource_type="evaluation_run",
            resource_id=run_id,
            request_id=request_id,
            metadata={
                "status_code": status.HTTP_503_SERVICE_UNAVAILABLE,
                "error_type": exc.__class__.__name__,
                **actor,
            },
        )
        await db_session.commit()

        log_evaluation_event(
            event="evaluation.run.enqueue_failed",
            organization_id=str(organization_id),
            user_id=log_user_id,
            job_id=str(run_id),
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            error=exc.__class__.__name__,
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Evaluation run could not be queued",
        ) from exc

    wrote_audit = await audit_log_service.record(
        db_session,
        organization_id=organization_id,
        user_id=user_id,
        action="evaluation.run.queued",
        resource_type="evaluation_run",
        resource_id=run_id,
        request_id=request_id,
        metadata={
            "task_id": str(task_result.id),
            "status_code": status.HTTP_202_ACCEPTED,
            **actor,
        },
    )
    await _safe_commit_audit_only(db_session, wrote_audit=wrote_audit)
