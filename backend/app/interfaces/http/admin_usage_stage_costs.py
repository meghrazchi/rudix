"""GET /admin/usage/stage-costs: per-stage chat cost and cost per question (0.9.0, R09-09).

Owner and admin only, admin rate limit, reporting session (read replica when fresh),
organisation-scoped, window of at most 90 days. Registered under ``# anchor: v090-B2``.
"""

from __future__ import annotations

from datetime import date
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import get_reporting_db_session, require_roles
from app.auth.models import AuthenticatedPrincipal
from app.core.logging import log_query_event
from app.domains.admin.schemas.usage_stage_costs import UsageStageCostsResponse
from app.domains.admin.services.usage_stage_costs import (
    MAX_WINDOW_DAYS,
    InvalidDateRangeError,
    get_stage_costs,
)
from app.models.enums import OrganizationRole
from app.rate_limit import RateLimitScope, enforce_rate_limit

router = APIRouter(prefix="/admin/usage", tags=["admin"])

_AdminRoles = Annotated[
    AuthenticatedPrincipal,
    Depends(require_roles(OrganizationRole.owner.value, OrganizationRole.admin.value)),
]
_RateLimit = Annotated[None, Depends(enforce_rate_limit(RateLimitScope.admin))]
_ReportingDB = Annotated[AsyncSession, Depends(get_reporting_db_session)]


def _org_id(principal: AuthenticatedPrincipal) -> UUID:
    try:
        return UUID(str(principal.organization_id))
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="Invalid organization context"
        ) from exc


@router.get("/stage-costs", response_model=UsageStageCostsResponse)
async def get_usage_stage_costs(
    principal: _AdminRoles,
    _: _RateLimit,
    db_session: _ReportingDB,
    from_date: Annotated[date | None, Query(alias="from")] = None,
    to_date: Annotated[date | None, Query(alias="to")] = None,
) -> UsageStageCostsResponse:
    """Token and cost totals per ledger stage, and cost per answered question overall and
    per plan key, for chat runs in ``[from, to]`` (UTC days; default the last 30 days)."""
    organization_id = _org_id(principal)
    try:
        response = await get_stage_costs(
            db_session, organization_id=organization_id, from_date=from_date, to_date=to_date
        )
    except InvalidDateRangeError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={
                "code": "invalid_date_range",
                "message": str(exc),
                "max_days": MAX_WINDOW_DAYS,
            },
        ) from exc
    log_query_event(
        event="admin.usage.stage_costs.read",
        organization_id=str(organization_id),
        user_id=principal.user_id,
        question_count=response.question_count,
        stage_count=len(response.stages),
    )
    return response
