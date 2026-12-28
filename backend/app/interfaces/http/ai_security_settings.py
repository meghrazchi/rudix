"""AI Protect settings routes (1.9.0): retention per organization (D29)."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import get_current_principal, require_permission
from app.auth.models import AuthenticatedPrincipal
from app.db.session import get_db_session
from app.domains.ai_security.schemas.settings import (
    AiSecuritySettingsRequest,
    AiSecuritySettingsResponse,
    MonitoringNoticeResponse,
)
from app.domains.ai_security.services.settings_service import AiSecuritySettingsService
from app.interfaces.http.ai_security_common import (
    http_errors,
    organization_uuid,
    request_id,
    user_uuid,
)
from app.models.permissions import PermissionType

router = APIRouter(prefix="/ai-security", tags=["ai-security"])
_service = AiSecuritySettingsService()


@router.get("/settings", response_model=AiSecuritySettingsResponse)
async def get_ai_security_settings(
    principal: Annotated[
        AuthenticatedPrincipal, Depends(require_permission(PermissionType.ai_security_view))
    ],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> AiSecuritySettingsResponse:
    return await _service.get(session, organization_id=organization_uuid(principal))


@router.put("/settings", response_model=AiSecuritySettingsResponse)
async def update_ai_security_settings(
    request: Request,
    payload: AiSecuritySettingsRequest,
    principal: Annotated[
        AuthenticatedPrincipal, Depends(require_permission(PermissionType.ai_security_manage))
    ],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> AiSecuritySettingsResponse:
    with http_errors():
        response = await _service.update(
            session,
            organization_id=organization_uuid(principal),
            user_id=user_uuid(principal),
            payload=payload,
            request_id=request_id(request),
        )
    await session.commit()
    return response


@router.get("/notice", response_model=MonitoringNoticeResponse)
async def get_monitoring_notice(
    principal: Annotated[AuthenticatedPrincipal, Depends(get_current_principal)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> MonitoringNoticeResponse:
    """For every member: is AI activity monitored for security, and for how long is it kept."""
    return await _service.notice(session, organization_id=organization_uuid(principal))
