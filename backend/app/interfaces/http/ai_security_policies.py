"""Detection policy routes (1.9.0, R19-03)."""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import require_permission
from app.auth.models import AuthenticatedPrincipal
from app.db.session import get_db_session
from app.domains.ai_security.schemas.policies import (
    PolicyCreateRequest,
    PolicyListResponse,
    PolicyResponse,
    PolicyUpdateRequest,
)
from app.domains.ai_security.services.policy_service import PolicyService
from app.interfaces.http.ai_security_common import (
    http_errors,
    organization_uuid,
    request_id,
    user_uuid,
)
from app.models.permissions import PermissionType

router = APIRouter(prefix="/ai-security/policies", tags=["ai-security"])
_service = PolicyService()

_Manager = Annotated[
    AuthenticatedPrincipal, Depends(require_permission(PermissionType.ai_security_manage))
]
_Session = Annotated[AsyncSession, Depends(get_db_session)]


@router.get("", response_model=PolicyListResponse)
async def list_policies(
    principal: Annotated[
        AuthenticatedPrincipal, Depends(require_permission(PermissionType.ai_security_view))
    ],
    session: _Session,
) -> PolicyListResponse:
    """All policies (bounded by ``AI_SECURITY_MAX_POLICIES``) and the detector catalogue."""
    response = await _service.list_policies(session, organization_id=organization_uuid(principal))
    # A new organization gets its built-in policies on first use.
    await session.commit()
    return response


@router.post("", response_model=PolicyResponse, status_code=status.HTTP_201_CREATED)
async def create_policy(
    request: Request, payload: PolicyCreateRequest, principal: _Manager, session: _Session
) -> PolicyResponse:
    with http_errors():
        response = await _service.create_policy(
            session,
            organization_id=organization_uuid(principal),
            user_id=user_uuid(principal),
            payload=payload,
            request_id=request_id(request),
        )
    await session.commit()
    return response


@router.put("/{policy_id}", response_model=PolicyResponse)
async def update_policy(
    request: Request,
    policy_id: UUID,
    payload: PolicyUpdateRequest,
    principal: _Manager,
    session: _Session,
) -> PolicyResponse:
    with http_errors():
        response = await _service.update_policy(
            session,
            organization_id=organization_uuid(principal),
            user_id=user_uuid(principal),
            policy_id=policy_id,
            payload=payload,
            request_id=request_id(request),
        )
    await session.commit()
    return response
