"""Who may use automations and how refusals look (AU-05). For signed-in people only: an API
key or a service account has nobody whose documents a run could read."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.automations.manage import Caller
from app.auth.dependencies import require_feature, require_roles
from app.auth.models import AuthenticatedPrincipal
from app.db.session import get_db_session
from app.domains.automations.errors import AutomationError
from app.domains.automations.services.owner import ADMIN_ROLES, OWNER_ROLES
from app.rate_limit import RateLimitScope, enforce_rate_limit

FEATURE = Depends(require_feature("automations"))
DbSession = Annotated[AsyncSession, Depends(get_db_session)]
# Actions that may cost a model call.
AskLimit = Annotated[None, Depends(enforce_rate_limit(RateLimitScope.chat))]
AdminLimit = Annotated[None, Depends(enforce_rate_limit(RateLimitScope.admin))]


def _caller(request: Request, principal: AuthenticatedPrincipal) -> Caller:
    if principal.api_key_permissions is not None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": "sign_in_required", "message": "Sign in to use automations"},
        )
    request_id = getattr(request.state, "request_id", None)
    try:
        return Caller(principal, request_id if isinstance(request_id, str) else None)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="No active organization context for principal",
        ) from exc


async def _person(
    request: Request,
    principal: Annotated[AuthenticatedPrincipal, Depends(require_roles(*OWNER_ROLES))],
) -> Caller:
    return _caller(request, principal)


async def _admin(
    request: Request,
    principal: Annotated[AuthenticatedPrincipal, Depends(require_roles(*sorted(ADMIN_ROLES)))],
) -> Caller:
    return _caller(request, principal)


Person = Annotated[Caller, Depends(_person)]
Admin = Annotated[Caller, Depends(_admin)]


def now() -> datetime:
    return datetime.now(tz=UTC)


Now = Annotated[datetime, Depends(now)]


@asynccontextmanager
async def refusals(session: AsyncSession) -> AsyncIterator[None]:
    """Every refusal has a code, a safe sentence, and nothing half written."""
    try:
        yield
    except AutomationError as exc:
        await session.rollback()
        raise HTTPException(
            status_code=exc.status_code,
            detail={"code": exc.code, "message": exc.message, **exc.details},
        ) from exc


def parse_id(value: str, code: str) -> UUID:
    """A malformed ID is the same 404 as an unknown one."""
    try:
        return UUID(value)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail={"code": code, "message": "Not found"}
        ) from exc
