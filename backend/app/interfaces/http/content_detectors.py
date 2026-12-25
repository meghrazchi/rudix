"""Content detector routes (1.9.0, R19-05)."""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.application import outbox
from app.application.ai_security.content_check import detect
from app.auth.dependencies import require_permission
from app.auth.models import AuthenticatedPrincipal
from app.db.session import get_db_session
from app.domains.ai_security.content.engine import Segment
from app.domains.ai_security.schemas.content import (
    ContentDetectorListResponse,
    ContentDetectorResponse,
    DetectorCreateRequest,
    DetectorTestRequest,
    DetectorTestResponse,
    DetectorUpdateRequest,
)
from app.domains.ai_security.services.content_detector_service import ContentDetectorService
from app.domains.ai_security.services.data_scan_policy_service import DataScanPolicyService
from app.interfaces.http.ai_security_common import (
    http_errors,
    organization_uuid,
    request_id,
    user_uuid,
)
from app.interfaces.http.data_scan import rescan_after_change
from app.models.ai_content import RescanTrigger
from app.models.permissions import PermissionType

router = APIRouter(prefix="/content-detectors", tags=["ai-security"])
_service = ContentDetectorService()
_policies = DataScanPolicyService()

_Manager = Annotated[
    AuthenticatedPrincipal, Depends(require_permission(PermissionType.ai_security_manage))
]
_Session = Annotated[AsyncSession, Depends(get_db_session)]


@router.get("", response_model=ContentDetectorListResponse)
async def list_detectors(
    principal: Annotated[
        AuthenticatedPrincipal, Depends(require_permission(PermissionType.ai_security_view))
    ],
    session: _Session,
) -> ContentDetectorListResponse:
    """All detectors, bounded by ``AI_SECURITY_MAX_CONTENT_DETECTORS``; the built-in one first."""
    response = await _service.list_detectors(session, organization_id=organization_uuid(principal))
    # The built-in detector is created on first use.
    await session.commit()
    return response


@router.post("", response_model=ContentDetectorResponse, status_code=status.HTTP_201_CREATED)
async def create_detector(
    request: Request, payload: DetectorCreateRequest, principal: _Manager, session: _Session
) -> ContentDetectorResponse:
    with http_errors():
        response = await _service.create_detector(
            session,
            organization_id=organization_uuid(principal),
            user_id=user_uuid(principal),
            payload=payload,
            request_id=request_id(request),
        )
    await session.commit()
    return response


@router.put("/{detector_id}", response_model=ContentDetectorResponse)
async def update_detector(
    request: Request,
    detector_id: UUID,
    payload: DetectorUpdateRequest,
    principal: _Manager,
    session: _Session,
) -> ContentDetectorResponse:
    with http_errors():
        response = await _service.update_detector(
            session,
            organization_id=organization_uuid(principal),
            user_id=user_uuid(principal),
            detector_id=detector_id,
            payload=payload,
            request_id=request_id(request),
        )
    organization_id = organization_uuid(principal)
    if await _policies.uses_detector(
        session, organization_id=organization_id, detector_id=detector_id
    ):
        await rescan_after_change(
            session,
            organization_id=organization_id,
            user_id=user_uuid(principal),
            trigger=RescanTrigger.detector_changed,
        )
    await session.commit()
    await outbox.publish_after_commit(session)
    return response


@router.post("/{detector_id}/test", response_model=DetectorTestResponse)
async def test_detector(
    detector_id: UUID, payload: DetectorTestRequest, principal: _Manager, session: _Session
) -> DetectorTestResponse:
    """Run one detector on the given text. The text is not stored or logged, and the response
    has counts only. A topic uses the organization's models (usage events are written)."""
    organization_id = organization_uuid(principal)
    with http_errors():
        spec = await _service.spec(
            session, organization_id=organization_id, detector_id=detector_id
        )
    # Release the connection before the model calls.
    await session.commit()
    result = (
        await detect(organization_id, [spec], [Segment(payload.text)], user_id=user_uuid(principal))
    )[0]
    return DetectorTestResponse(
        detector_id=spec.id,
        detector_version=spec.version,
        matched=result.count > 0,
        count=result.count,
        confidence=result.band if result.count else None,
        categories=dict(result.categories),
        error=result.error,
    )
