"""Access helpers shared by the portability routers (R17-09).

Owner only: ``organization_data:export`` and ``organization_data:import`` are owner-only
permissions, so custom roles, API keys and service accounts are refused by
``require_owner_permission``. The import routes exist only while ``ORG_IMPORT_API_ENABLED``.
"""

from __future__ import annotations

from typing import Annotated, NoReturn
from uuid import UUID

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.portability.org_data_api import (
    PortabilityApiError,
    require_full_export_flag,
)
from app.auth.dependencies import get_current_principal
from app.auth.models import AuthenticatedPrincipal
from app.auth.owner_permissions import require_owner_permission
from app.auth.recent_auth import verify_recent_auth
from app.core.config import settings
from app.db.session import get_db_session
from app.models.permissions import PermissionType
from app.rate_limit.org_action import enforce_org_action_limit

EXPORT_REAUTH_ACTION = "organization_data.export"
EXPORT_PERMISSION = PermissionType.organization_data_export.value
IMPORT_PERMISSION = PermissionType.organization_data_import.value

OwnerExport = Annotated[
    AuthenticatedPrincipal, Depends(require_owner_permission(EXPORT_PERMISSION))
]
OwnerImport = Annotated[
    AuthenticatedPrincipal, Depends(require_owner_permission(IMPORT_PERMISSION))
]


async def import_api_enabled() -> None:
    """Hide the import routes (404) unless the operator turned the API on."""
    if not settings.org_import_api_enabled:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not Found")


def raise_api(error: PortabilityApiError) -> NoReturn:
    raise HTTPException(status_code=error.status_code, detail=error.detail()) from None


def organization_id(principal: AuthenticatedPrincipal) -> UUID:
    try:
        return UUID(str(principal.organization_id))
    except ValueError:
        raise HTTPException(status_code=403, detail="Invalid organization context") from None


def user_id(principal: AuthenticatedPrincipal) -> UUID:
    try:
        return UUID(str(principal.user_id))
    except ValueError:
        raise HTTPException(status_code=403, detail="Invalid principal context") from None


def request_id(request: Request) -> str | None:
    value = getattr(request.state, "request_id", None)
    if isinstance(value, str) and value.strip():
        return value
    return request.headers.get("x-request-id")


async def guard_full_export(
    request: Request, principal: AuthenticatedPrincipal, db_session: AsyncSession
) -> None:
    """Owner permission, feature flag, rate limit, then the single-use re-authentication.

    The order matters: a caller refused by an earlier check never uses up its token.
    """
    await require_owner_permission(EXPORT_PERMISSION)(request, principal, db_session)
    try:
        await require_full_export_flag(db_session, organization_id(principal))
    except PortabilityApiError as exc:
        raise_api(exc)
    await enforce_org_action_limit(
        action="portability.export",
        organization_id=str(organization_id(principal)),
        limit=settings.rate_limit_portability_requests,
    )
    await verify_recent_auth(request, principal, db_session, EXPORT_REAUTH_ACTION)


async def import_upload_limit(principal: OwnerImport) -> None:
    await enforce_org_action_limit(
        action="portability.import_upload",
        organization_id=str(organization_id(principal)),
        limit=settings.rate_limit_portability_requests,
    )


CurrentPrincipal = Annotated[AuthenticatedPrincipal, Depends(get_current_principal)]
DbSession = Annotated[AsyncSession, Depends(get_db_session)]
