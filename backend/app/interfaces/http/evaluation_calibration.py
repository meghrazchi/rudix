"""The judge's calibration set and agreement (R18-09). Owners and admins only: examples
hold free text copied from documents."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Response, status

from app.domains.evaluations.schemas.run_api import (
    CalibrationExampleListResponse,
    CalibrationExampleRequest,
    CalibrationExampleResponse,
    CalibrationJudge,
    CalibrationStartResponse,
    CalibrationStatusResponse,
)
from app.domains.evaluations.services import calibration
from app.domains.evaluations.services.calibration_requests import request_calibration
from app.interfaces.http.evaluation_access import (
    AdminLimit,
    DbSession,
    EvaluationLimit,
    ReviewPrincipal,
    actor_user_of,
    organization_of,
    parse_id,
)
from app.models.evaluation_judge import EvaluationCalibrationExample
from app.workers.evaluation.tasks import calibrate_evaluation_judge

router = APIRouter(prefix="/evaluations/calibration", tags=["evaluations"])


def _example(row: EvaluationCalibrationExample) -> CalibrationExampleResponse:
    return CalibrationExampleResponse(
        example_id=str(row.id),
        question=row.question,
        answer=row.answer,
        expected_answer=row.expected_answer,
        context=list(row.context or []),
        human_scores=dict(row.human_scores or {}),
        created_at=row.created_at,
    )


def _invalid(exc: Exception) -> HTTPException:
    return HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc))


@router.get("", response_model=CalibrationStatusResponse)
async def get_calibration_status(
    principal: ReviewPrincipal, db_session: DbSession
) -> CalibrationStatusResponse:
    organization_id = organization_of(principal)
    judge = await calibration.current_judge(db_session, organization_id)
    state = await calibration.calibration_status(
        db_session, organization_id=organization_id, config_digest=judge.digest
    )
    return CalibrationStatusResponse(
        judge=CalibrationJudge(
            provider=judge.provider, model=judge.model, prompt_version=judge.prompt_version
        ),
        **state,
    )


@router.get("/examples", response_model=CalibrationExampleListResponse)
async def list_calibration_examples(
    principal: ReviewPrincipal,
    db_session: DbSession,
    after_id: Annotated[str | None, Query(max_length=64)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> CalibrationExampleListResponse:
    rows = await calibration.list_examples(
        db_session,
        organization_id=organization_of(principal),
        after_id=parse_id(after_id, "Calibration example") if after_id else None,
        limit=limit + 1,
    )
    page = rows[:limit]
    return CalibrationExampleListResponse(
        items=[_example(row) for row in page],
        next_after_id=str(page[-1].id) if len(rows) > limit else None,
    )


@router.post(
    "/examples",
    response_model=CalibrationExampleResponse,
    status_code=status.HTTP_201_CREATED,
)
async def add_calibration_example(
    payload: CalibrationExampleRequest,
    principal: ReviewPrincipal,
    _: AdminLimit,
    db_session: DbSession,
) -> CalibrationExampleResponse:
    try:
        row = await calibration.add_example(
            db_session,
            organization_id=organization_of(principal),
            created_by_id=actor_user_of(principal),
            **payload.model_dump(),
        )
    except calibration.CalibrationError as exc:
        raise _invalid(exc) from exc
    await db_session.commit()
    await db_session.refresh(row)
    return _example(row)


@router.delete("/examples/{example_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_calibration_example(
    example_id: str,
    principal: ReviewPrincipal,
    _: AdminLimit,
    db_session: DbSession,
) -> Response:
    deleted = await calibration.delete_example(
        db_session,
        organization_id=organization_of(principal),
        example_id=parse_id(example_id, "Calibration example"),
    )
    if not deleted:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Calibration example not found"
        )
    await db_session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/run", response_model=CalibrationStartResponse, status_code=status.HTTP_202_ACCEPTED)
async def start_calibration(
    principal: ReviewPrincipal,
    _: EvaluationLimit,
    __: AdminLimit,
    db_session: DbSession,
) -> CalibrationStartResponse:
    try:
        calibration_id = await request_calibration(
            db_session,
            organization_id=organization_of(principal),
            user_id=actor_user_of(principal),
            enqueue=calibrate_evaluation_judge.delay,
        )
    except calibration.CalibrationError as exc:
        raise _invalid(exc) from exc
    return CalibrationStartResponse(calibration_id=calibration_id)
