"""The pinned reference run of a dataset (R18-09)."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, status

from app.domains.evaluations.repositories.comparison import ComparisonRepository
from app.domains.evaluations.repositories.evaluations import EvaluationRepository
from app.domains.evaluations.schemas.run_api import ReferenceRunRequest, ReferenceRunResponse
from app.domains.evaluations.services.run_comparison import (
    ComparisonInvalidError,
    ComparisonNotFoundError,
    pin_reference_run,
)
from app.interfaces.http.evaluation_access import (
    AdminLimit,
    DbSession,
    ReviewPrincipal,
    ViewPrincipal,
    actor_user_of,
    organization_of,
    parse_id,
)

router = APIRouter(prefix="/evaluation-sets", tags=["evaluation-sets"])
evaluation_repository = EvaluationRepository()
comparison_repository = ComparisonRepository()


async def _require_set(db_session: DbSession, set_id: str, principal: ViewPrincipal) -> None:
    found = await evaluation_repository.get_evaluation_set(
        db_session,
        evaluation_set_id=parse_id(set_id, "Evaluation set"),
        organization_id=organization_of(principal),
    )
    if found is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Evaluation set not found"
        )


@router.get("/{evaluation_set_id}/reference-run", response_model=ReferenceRunResponse)
async def get_reference_run(
    evaluation_set_id: str, principal: ViewPrincipal, db_session: DbSession
) -> ReferenceRunResponse:
    await _require_set(db_session, evaluation_set_id, principal)
    pinned = await comparison_repository.get_reference(
        db_session,
        organization_id=organization_of(principal),
        evaluation_set_id=parse_id(evaluation_set_id, "Evaluation set"),
    )
    return ReferenceRunResponse(
        evaluation_set_id=evaluation_set_id,
        reference_run_id=str(pinned.run_id) if pinned else None,
    )


@router.put("/{evaluation_set_id}/reference-run", response_model=ReferenceRunResponse)
async def put_reference_run(
    evaluation_set_id: str,
    payload: ReferenceRunRequest,
    principal: ReviewPrincipal,
    _: AdminLimit,
    db_session: DbSession,
) -> ReferenceRunResponse:
    await _require_set(db_session, evaluation_set_id, principal)
    try:
        row = await pin_reference_run(
            db_session,
            organization_id=organization_of(principal),
            evaluation_set_id=parse_id(evaluation_set_id, "Evaluation set"),
            run_id=parse_id(payload.run_id, "Evaluation run") if payload.run_id else None,
            user_id=actor_user_of(principal),
        )
    except ComparisonNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ComparisonInvalidError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    await db_session.commit()
    return ReferenceRunResponse(
        evaluation_set_id=evaluation_set_id,
        reference_run_id=str(row.run_id) if row else None,
    )
