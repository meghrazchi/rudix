"""Recurring evaluation runs (R18-11). Changes are decisions of people (owner, admin)."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status

from app.application.evaluations import schedules
from app.auth.dependencies import require_feature
from app.domains.evaluations.repositories import schedules as repository
from app.domains.evaluations.schemas.schedules import (
    ScheduleCreateRequest,
    ScheduleListResponse,
    ScheduleResponse,
    ScheduleUpdateRequest,
)
from app.interfaces.http.evaluation_access import (
    AdminLimit,
    DbSession,
    ReviewPrincipal,
    ViewPrincipal,
    actor_user_of,
    organization_of,
    parse_id,
    request_id_of,
)

router = APIRouter(prefix="/evaluations/schedules", tags=["evaluations"])
_ENABLED = Depends(require_feature("evaluation_schedules"))
_WHAT = "Evaluation schedule"


@router.get("", response_model=ScheduleListResponse)
async def list_evaluation_schedules(
    principal: ViewPrincipal,
    db_session: DbSession,
    after_id: Annotated[str | None, Query(max_length=64)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> ScheduleListResponse:
    rows = await repository.list_page(
        db_session,
        organization_id=organization_of(principal),
        after_id=parse_id(after_id, _WHAT) if after_id else None,
        limit=limit + 1,
    )
    page = rows[:limit]
    return ScheduleListResponse(
        items=[schedules.to_response(row) for row in page],
        next_after_id=str(page[-1].id) if len(rows) > limit else None,
    )


@router.get("/{schedule_id}", response_model=ScheduleResponse)
async def get_evaluation_schedule(
    schedule_id: str, principal: ViewPrincipal, db_session: DbSession
) -> ScheduleResponse:
    row = await repository.get(
        db_session,
        organization_id=organization_of(principal),
        schedule_id=parse_id(schedule_id, _WHAT),
    )
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail=f"{_WHAT} not found")
    return schedules.to_response(row)


@router.post(
    "",
    response_model=ScheduleResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[_ENABLED],
)
async def create_evaluation_schedule(
    payload: ScheduleCreateRequest,
    request: Request,
    principal: ReviewPrincipal,
    _: AdminLimit,
    db_session: DbSession,
) -> ScheduleResponse:
    row = await schedules.create(
        db_session,
        principal=principal,
        organization_id=organization_of(principal),
        user_id=actor_user_of(principal),
        payload=payload,
        request_id=request_id_of(request),
    )
    return schedules.to_response(row)


@router.patch("/{schedule_id}", response_model=ScheduleResponse)
async def update_evaluation_schedule(
    schedule_id: str,
    payload: ScheduleUpdateRequest,
    request: Request,
    principal: ReviewPrincipal,
    _: AdminLimit,
    db_session: DbSession,
) -> ScheduleResponse:
    # Disabling stays possible when the feature is off; anything else needs it on.
    if payload.model_dump(exclude_unset=True) != {"enabled": False}:
        await require_feature("evaluation_schedules")(principal, db_session)
    row = await schedules.update(
        db_session,
        principal=principal,
        organization_id=organization_of(principal),
        user_id=actor_user_of(principal),
        schedule_id=parse_id(schedule_id, _WHAT),
        payload=payload,
        request_id=request_id_of(request),
    )
    return schedules.to_response(row)


@router.delete("/{schedule_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_evaluation_schedule(
    schedule_id: str,
    request: Request,
    principal: ReviewPrincipal,
    _: AdminLimit,
    db_session: DbSession,
) -> Response:
    await schedules.delete(
        db_session,
        organization_id=organization_of(principal),
        user_id=actor_user_of(principal),
        schedule_id=parse_id(schedule_id, _WHAT),
        request_id=request_id_of(request),
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)
