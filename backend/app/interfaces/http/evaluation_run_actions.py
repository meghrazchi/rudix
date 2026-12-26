"""Cancel, retry, re-run and human review of evaluation runs (R18-09)."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request, status

from app.application.evaluations import run_actions
from app.application.evaluations.progress import publish_run
from app.auth.role_or_scope import credential_actor_metadata
from app.domains.admin.services.audit_service import AuditLogService
from app.domains.evaluations.repositories.evaluations import EvaluationRepository
from app.domains.evaluations.schemas.run_api import (
    ReviewRequest,
    RunActionResponse,
    RunItemReview,
)
from app.domains.evaluations.services.item_review import (
    ReviewConflictError,
    ReviewInvalidError,
    ReviewNotFoundError,
    record_review,
)
from app.domains.quota.services.plan_enforcement_service import plan_enforcement_service
from app.interfaces.http.evaluation_access import (
    AdminLimit,
    DbSession,
    EvaluationLimit,
    ReviewPrincipal,
    RunPrincipal,
    actor_user_of,
    load_run,
    organization_of,
    parse_id,
    request_id_of,
)
from app.workers.evaluation_tasks import run_evaluation as run_evaluation_task

router = APIRouter(prefix="/evaluations/runs", tags=["evaluations"])
evaluation_repository = EvaluationRepository()
audit_log_service = AuditLogService()


@router.post("/{evaluation_run_id}/cancel", response_model=RunActionResponse)
async def cancel_evaluation_run(
    evaluation_run_id: str,
    request: Request,
    principal: RunPrincipal,
    _: AdminLimit,
    db_session: DbSession,
) -> RunActionResponse:
    run = await load_run(db_session, principal, evaluation_run_id)
    run_id, organization_id = run.id, organization_of(principal)
    result = await run_actions.cancel_run(
        db_session,
        organization_id=organization_id,
        user_id=actor_user_of(principal),
        run=run,
        actor=credential_actor_metadata(principal),
        request_id=request_id_of(request),
        audit_log_service=audit_log_service,
    )
    await publish_run(organization_id, run_id, status=result)
    return RunActionResponse(evaluation_run_id=str(run_id), status=result)


@router.post(
    "/{evaluation_run_id}/retry",
    response_model=RunActionResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
async def retry_evaluation_run(
    evaluation_run_id: str,
    request: Request,
    principal: RunPrincipal,
    _: EvaluationLimit,
    __: AdminLimit,
    db_session: DbSession,
) -> RunActionResponse:
    run = await load_run(db_session, principal, evaluation_run_id)
    run_id, organization_id = run.id, organization_of(principal)
    result = await run_actions.retry_errored(
        db_session,
        principal=principal,
        organization_id=organization_id,
        user_id=actor_user_of(principal),
        run=run,
        actor=credential_actor_metadata(principal),
        request_id=request_id_of(request),
        evaluation_repository=evaluation_repository,
        audit_log_service=audit_log_service,
        plan_enforcement_service=plan_enforcement_service,
        run_evaluation_task=run_evaluation_task,
    )
    await publish_run(organization_id, run_id, status=result)
    return RunActionResponse(evaluation_run_id=str(run_id), status=result)


@router.post(
    "/{evaluation_run_id}/rerun",
    response_model=RunActionResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
async def rerun_evaluation_run(
    evaluation_run_id: str,
    request: Request,
    principal: RunPrincipal,
    _: EvaluationLimit,
    __: AdminLimit,
    db_session: DbSession,
) -> RunActionResponse:
    source = await load_run(db_session, principal, evaluation_run_id)
    organization_id = organization_of(principal)
    run = await run_actions.rerun(
        db_session,
        principal=principal,
        organization_id=organization_id,
        user_id=actor_user_of(principal),
        source=source,
        actor=credential_actor_metadata(principal),
        request_id=request_id_of(request),
        evaluation_repository=evaluation_repository,
        audit_log_service=audit_log_service,
        plan_enforcement_service=plan_enforcement_service,
        run_evaluation_task=run_evaluation_task,
    )
    await publish_run(organization_id, run.id, status="queued")
    return RunActionResponse(evaluation_run_id=str(run.id), status="queued")


@router.post("/{evaluation_run_id}/items/{item_id}/review", response_model=RunItemReview)
async def review_evaluation_item(
    evaluation_run_id: str,
    item_id: str,
    payload: ReviewRequest,
    principal: ReviewPrincipal,
    _: AdminLimit,
    db_session: DbSession,
) -> RunItemReview:
    try:
        review = await record_review(
            db_session,
            organization_id=organization_of(principal),
            run_id=parse_id(evaluation_run_id, "Evaluation run"),
            item_id=parse_id(item_id, "Evaluation run item"),
            metric=payload.metric,
            score=payload.score,
            reason=payload.reason,
            reviewer_id=actor_user_of(principal),
        )
    except ReviewNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ReviewConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except ReviewInvalidError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from exc
    await db_session.commit()
    await db_session.refresh(review)
    return RunItemReview(
        metric=review.metric,
        judge_score=review.judge_score,
        override_score=review.override_score,
        reason=review.reason,
        reviewer_id=str(review.reviewer_id) if review.reviewer_id else None,
        updated_at=review.updated_at,
    )
