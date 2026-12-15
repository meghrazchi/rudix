"""Access helpers shared by the portability routers (R17-09).

Owner only: ``organization_data:export`` and ``organization_data:import`` are owner-only
permissions, so custom roles, API keys and service accounts are refused by
``require_owner_permission``. The import routes exist only while ``ORG_IMPORT_API_ENABLED``.
"""

from __future__ import annotations

from contextvars import Token
from typing import Annotated, NoReturn
from uuid import UUID

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.portability.org_data_api import (
    PortabilityApiError,
    check_passphrase,
    export_options,
    require_full_export_flag,
)
from app.auth.dependencies import get_current_principal
from app.auth.models import AuthenticatedPrincipal
from app.auth.owner_permissions import require_owner_permission
from app.auth.recent_auth import verify_recent_auth
from app.auth.step_up import is_exempt
from app.core.config import settings
from app.core.step_up_context import mark_step_up
from app.db.session import get_db_session
from app.domains.admin.schemas.portability import WorkspaceExportRequest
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
    request: Request,
    principal: AuthenticatedPrincipal,
    db_session: AsyncSession,
    payload: WorkspaceExportRequest,
) -> Token[str | None] | None:
    """Owner permission, flag, pure validation, rate limit, then the single-use re-auth.

    The order matters: a caller refused by an earlier check (or sending an invalid body)
    never uses up its token. Returns the step-up marker (``None`` when exempt) that the
    caller clears when the request is done, so the audit rows carry ``step_up: true``.
    """
    await require_owner_permission(EXPORT_PERMISSION)(request, principal, db_session)
    try:
        await require_full_export_flag(db_session, organization_id(principal))
        check_passphrase(payload.passphrase.get_secret_value() if payload.passphrase else None)
        export_options(payload)
    except PortabilityApiError as exc:
        raise_api(exc)
    await enforce_org_action_limit(
        action="portability.export",
        organization_id=str(organization_id(principal)),
        limit=settings.rate_limit_portability_requests,
    )
    await verify_recent_auth(request, principal, db_session, EXPORT_REAUTH_ACTION)
    if is_exempt(principal):
        return None
    return mark_step_up(EXPORT_REAUTH_ACTION)


async def import_upload_limit(principal: OwnerImport) -> None:
    await enforce_org_action_limit(
        action="portability.import_upload",
        organization_id=str(organization_id(principal)),
        limit=settings.rate_limit_portability_requests,
    )


async def import_chunk_limit(principal: OwnerImport) -> None:
    await enforce_org_action_limit(
        action="portability.import_chunk",
        organization_id=str(organization_id(principal)),
        limit=settings.rate_limit_portability_chunk_requests,
    )


CurrentPrincipal = Annotated[AuthenticatedPrincipal, Depends(get_current_principal)]
DbSession = Annotated[AsyncSession, Depends(get_db_session)]
