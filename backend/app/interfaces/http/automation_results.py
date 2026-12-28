"""The inbox: results of the signed-in person's automations (AU-05)."""

from __future__ import annotations

from typing import Annotated, cast
from uuid import UUID

from fastapi import APIRouter, Query, Response, status

from app.application.automations import follow_up, present, results
from app.domains.automations.repositories import results as repository
from app.domains.automations.schemas.api import (
    FollowUpResponse,
    RatingRequest,
    ResultListResponse,
    ResultResponse,
)
from app.interfaces.http.automation_access import (
    FEATURE,
    DbSession,
    Now,
    Person,
    parse_id,
    refusals,
)
from app.shared.pagination.cursor import decode_cursor, encode_cursor

router = APIRouter(prefix="/automations/results", tags=["automations"], dependencies=[FEATURE])
_SORT = "automation_results"
_WHAT = "result_not_found"


@router.get("", response_model=ResultListResponse)
async def list_automation_results(
    caller: Person,
    session: DbSession,
    unread: bool = False,
    automation_id: Annotated[UUID | None, Query()] = None,
    cursor: Annotated[str | None, Query(max_length=1024)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> ResultListResponse:
    """Newest first. Numbers only; the text needs the read check of the detail route."""
    before = cast("tuple", tuple(decode_cursor(cursor, _SORT))) if cursor else None
    rows = await repository.list_own(
        session,
        organization_id=caller.organization_id,
        user_id=caller.user_id,
        limit=limit + 1,
        unread=unread,
        automation_id=automation_id,
        before=before,
    )
    page = rows[:limit]
    last = page[-1][0] if len(rows) > limit else None
    return ResultListResponse(
        items=await present.result_summaries(session, caller, page),
        next_cursor=encode_cursor(_SORT, (last.created_at, last.id)) if last else None,
        unread=await repository.count_unread(
            session, organization_id=caller.organization_id, user_id=caller.user_id
        ),
    )


@router.get("/{result_id}", response_model=ResultResponse)
async def get_automation_result(
    result_id: str, caller: Person, session: DbSession
) -> ResultResponse:
    """Only parts whose documents the reader may open now; also for own results."""
    async with refusals(session):
        result, row = await results.load(
            session,
            organization_id=caller.organization_id,
            user_id=caller.user_id,
            result_id=parse_id(result_id, _WHAT),
        )
        return await present.result_detail(session, caller, result, row)


@router.put("/{result_id}/read", status_code=status.HTTP_204_NO_CONTENT)
async def mark_automation_result_read(
    result_id: str, caller: Person, session: DbSession, now: Now
) -> Response:
    async with refusals(session):
        await results.mark_read(
            session,
            organization_id=caller.organization_id,
            user_id=caller.user_id,
            result_id=parse_id(result_id, _WHAT),
            now=now,
        )
        await session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.put("/{result_id}/rating", status_code=status.HTTP_204_NO_CONTENT)
async def rate_automation_result(
    result_id: str, payload: RatingRequest, caller: Person, session: DbSession, now: Now
) -> Response:
    """ "Was this useful?" Only the owner sees the answer; it is not used for training."""
    async with refusals(session):
        await results.mark_read(
            session,
            organization_id=caller.organization_id,
            user_id=caller.user_id,
            result_id=parse_id(result_id, _WHAT),
            now=now,
            rating=payload.rating.value,
        )
        await session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/{result_id}/follow-up",
    response_model=FollowUpResponse,
    status_code=status.HTTP_201_CREATED,
)
async def follow_up_automation_result(
    result_id: str, caller: Person, session: DbSession
) -> FollowUpResponse:
    async with refusals(session):
        chat_id, scope = await follow_up.follow_up(
            session,
            principal=caller.principal,
            user_id=caller.user_id,
            result_id=parse_id(result_id, _WHAT),
        )
        await session.commit()
    return FollowUpResponse(chat_session_id=str(chat_id), scope=scope)
