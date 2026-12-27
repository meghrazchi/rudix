"""Automations of the organization for admins (AU-12): never settings or results."""

from __future__ import annotations

from typing import Annotated, cast

from fastapi import APIRouter, Query, Response, status

from app.application.automations import admin, owner_changes, present
from app.domains.automations.schemas.api import (
    AdminAutomationListResponse,
    AdminAutomationSettings,
    AutomationResponse,
    UpdateAdminAutomationSettings,
)
from app.interfaces.http.automation_access import (
    FEATURE,
    Admin,
    AdminLimit,
    DbSession,
    Now,
    parse_id,
    refusals,
)
from app.shared.pagination.cursor import decode_cursor, encode_cursor

router = APIRouter(prefix="/admin/automations", tags=["admin"], dependencies=[FEATURE])
_SORT = "admin_automations"
_WHAT = "automation_not_found"


@router.get("", response_model=AdminAutomationListResponse)
async def list_organization_automations(
    caller: Admin,
    session: DbSession,
    now: Now,
    needs_attention: bool = False,
    cursor: Annotated[str | None, Query(max_length=1024)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> AdminAutomationListResponse:
    rows = await admin.list_all(
        session,
        organization_id=caller.organization_id,
        now=now,
        limit=limit + 1,
        needs_attention=needs_attention,
        before=cast("tuple", tuple(decode_cursor(cursor, _SORT))) if cursor else None,
    )
    page = rows[:limit]
    more = len(rows) > limit
    return AdminAutomationListResponse(
        items=[item for item, _ in page],
        next_cursor=(
            encode_cursor(_SORT, (page[-1][1], parse_id(page[-1][0].id, _WHAT))) if more else None
        ),
    )


@router.get("/settings", response_model=AdminAutomationSettings)
async def get_automation_settings(
    caller: Admin, session: DbSession, now: Now
) -> AdminAutomationSettings:
    return await admin.read_settings(session, organization_id=caller.organization_id, now=now)


@router.put("/settings", response_model=AdminAutomationSettings)
async def update_automation_settings(
    payload: UpdateAdminAutomationSettings,
    caller: Admin,
    session: DbSession,
    now: Now,
    _: AdminLimit,
) -> AdminAutomationSettings:
    await admin.update_settings(session, caller, payload)
    return await admin.read_settings(session, organization_id=caller.organization_id, now=now)


@router.post("/{automation_id}/pause", status_code=status.HTTP_204_NO_CONTENT)
async def pause_organization_automation(
    automation_id: str, caller: Admin, session: DbSession, now: Now, _: AdminLimit
) -> Response:
    async with refusals(session):
        await admin.pause_by_admin(session, caller, parse_id(automation_id, _WHAT), now=now)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/{automation_id}/take-over", response_model=AutomationResponse)
async def take_over_automation(
    automation_id: str, caller: Admin, session: DbSession, now: Now, _: AdminLimit
) -> AutomationResponse:
    """Of a person who left. It stays paused until the admin turns it on."""
    async with refusals(session):
        return present.automation(
            await owner_changes.take_over(session, caller, parse_id(automation_id, _WHAT), now=now)
        )
