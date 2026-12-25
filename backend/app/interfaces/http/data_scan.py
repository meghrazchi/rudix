"""Data scan policies, findings, insights, and rescans (1.9.0, R19-06)."""

from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.application import outbox
from app.application.ai_security.gate import data_scan
from app.application.ai_security.rescan import queue_document, start_run
from app.auth.dependencies import require_permission
from app.auth.models import AuthenticatedPrincipal
from app.db.session import get_db_session
from app.domains.admin.services.audit_service import AuditLogService
from app.domains.ai_security.errors import ConflictError
from app.domains.ai_security.repositories.findings import FindingFilters
from app.domains.ai_security.schemas.data_scan import (
    DataScanInsightsResponse,
    DataScanPolicyCreateRequest,
    DataScanPolicyListResponse,
    DataScanPolicyResponse,
    DataScanPolicyUpdateRequest,
    FindingListResponse,
    FindingResponse,
    FindingUpdateRequest,
    RescanResponse,
)
from app.domains.ai_security.services.data_scan_policy_service import DataScanPolicyService
from app.domains.ai_security.services.finding_service import FindingService, rescan_response
from app.interfaces.http.ai_security_common import (
    http_errors,
    organization_uuid,
    request_id,
    user_uuid,
)
from app.models.ai_content import ConfidenceBand, FindingStatus, RescanTrigger
from app.models.permissions import PermissionType

router = APIRouter(prefix="/data-scan", tags=["ai-security"])
_policies = DataScanPolicyService()
_findings = FindingService()
_audit = AuditLogService()
_IDEMPOTENCY_KEY = re.compile(r"[A-Za-z0-9_.:-]{8,128}")

_Viewer = Annotated[
    AuthenticatedPrincipal, Depends(require_permission(PermissionType.ai_security_view))
]
_Manager = Annotated[
    AuthenticatedPrincipal, Depends(require_permission(PermissionType.ai_security_manage))
]
_Session = Annotated[AsyncSession, Depends(get_db_session)]


async def rescan_after_change(
    session: AsyncSession, *, organization_id: UUID, user_id: UUID, trigger: RescanTrigger
) -> None:
    """In the transaction of the change. With the feature off nothing is scanned."""
    if await data_scan.enabled(session, organization_id):
        await start_run(session, organization_id=organization_id, user_id=user_id, trigger=trigger)


@router.get("/policies", response_model=DataScanPolicyListResponse)
async def list_policies(principal: _Viewer, session: _Session) -> DataScanPolicyListResponse:
    """All policies, bounded by ``AI_SECURITY_MAX_DATA_SCAN_POLICIES``."""
    organization_id = organization_uuid(principal)
    return DataScanPolicyListResponse(
        enforced=await data_scan.enabled(session, organization_id),
        items=await _policies.list_policies(session, organization_id=organization_id),
    )


@router.post(
    "/policies", response_model=DataScanPolicyResponse, status_code=status.HTTP_201_CREATED
)
async def create_policy(
    request: Request, payload: DataScanPolicyCreateRequest, principal: _Manager, session: _Session
) -> DataScanPolicyResponse:
    organization_id, user_id = organization_uuid(principal), user_uuid(principal)
    with http_errors():
        response = await _policies.create_policy(
            session,
            organization_id=organization_id,
            user_id=user_id,
            payload=payload,
            request_id=request_id(request),
        )
    await rescan_after_change(
        session,
        organization_id=organization_id,
        user_id=user_id,
        trigger=RescanTrigger.policy_changed,
    )
    await session.commit()
    await outbox.publish_after_commit(session)
    return response


@router.put("/policies/{policy_id}", response_model=DataScanPolicyResponse)
async def update_policy(
    request: Request,
    policy_id: UUID,
    payload: DataScanPolicyUpdateRequest,
    principal: _Manager,
    session: _Session,
) -> DataScanPolicyResponse:
    organization_id, user_id = organization_uuid(principal), user_uuid(principal)
    with http_errors():
        response = await _policies.update_policy(
            session,
            organization_id=organization_id,
            user_id=user_id,
            policy_id=policy_id,
            payload=payload,
            request_id=request_id(request),
        )
    await rescan_after_change(
        session,
        organization_id=organization_id,
        user_id=user_id,
        trigger=RescanTrigger.policy_changed,
    )
    await session.commit()
    await outbox.publish_after_commit(session)
    return response


@router.get("/findings", response_model=FindingListResponse)
async def list_findings(
    principal: _Viewer,
    session: _Session,
    finding_status: Annotated[FindingStatus | None, Query(alias="status")] = None,
    detector_id: Annotated[UUID | None, Query()] = None,
    document_id: Annotated[UUID | None, Query()] = None,
    confidence: Annotated[ConfidenceBand | None, Query()] = None,
    over_shared: Annotated[bool | None, Query()] = None,
    cursor: Annotated[str | None, Query(max_length=1024)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> FindingListResponse:
    """Newest first, keyset pages."""
    return await _findings.list_findings(
        session,
        principal=principal,
        organization_id=organization_uuid(principal),
        filters=FindingFilters(
            status=finding_status,
            detector_id=detector_id,
            document_id=document_id,
            confidence=confidence,
            over_shared=over_shared,
        ),
        cursor=cursor,
        limit=limit,
    )


@router.patch("/findings/{finding_id}", response_model=FindingResponse)
async def review_finding(
    request: Request,
    finding_id: UUID,
    payload: FindingUpdateRequest,
    principal: _Manager,
    session: _Session,
) -> FindingResponse:
    organization_id = organization_uuid(principal)
    with http_errors():
        response = await _findings.review(
            session,
            principal=principal,
            organization_id=organization_id,
            user_id=user_uuid(principal),
            finding_id=finding_id,
            payload=payload,
            request_id=request_id(request),
        )
    if await data_scan.enabled(session, organization_id):
        # The policies look at the document again: an accepted finding may end a restriction.
        await queue_document(
            session,
            organization_id=organization_id,
            document_id=response.document_id,
            reason=datetime.now(UTC).isoformat(),
        )
    await session.commit()
    await outbox.publish_after_commit(session)
    return response


@router.get("/insights", response_model=DataScanInsightsResponse)
async def data_scan_insights(principal: _Viewer, session: _Session) -> DataScanInsightsResponse:
    return await _findings.insights(session, organization_id=organization_uuid(principal))


@router.post(
    "/rescan",
    response_model=RescanResponse,
    status_code=status.HTTP_202_ACCEPTED,
    responses={
        400: {"description": "Missing or invalid Idempotency-Key."},
        409: {"description": "The feature is off, or a rescan is already running."},
    },
)
async def rescan(
    request: Request,
    principal: _Manager,
    session: _Session,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> RescanResponse:
    """Scan every indexed document again. The same key returns the same run."""
    key = (idempotency_key or "").strip()
    if not _IDEMPOTENCY_KEY.fullmatch(key):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "code": "invalid_idempotency_key",
                "message": "Send an Idempotency-Key header of 8-128 letters, digits, or _ . : -",
            },
        )
    organization_id, user_id = organization_uuid(principal), user_uuid(principal)
    with http_errors():
        if not await data_scan.enabled(session, organization_id):
            raise ConflictError("data_scan_disabled", "Data scan policies are not enabled")
        run = await start_run(
            session,
            organization_id=organization_id,
            user_id=user_id,
            trigger=RescanTrigger.manual,
            key=key,
        )
    response = rescan_response(run)
    await _audit.record(
        session,
        organization_id=organization_id,
        user_id=user_id,
        action="ai_security.data_scan.rescan_requested",
        resource_type="data_scan_run",
        resource_id=run.id,
        request_id=request_id(request),
        metadata={"documents_total": run.documents_total},
    )
    await session.commit()
    await outbox.publish_after_commit(session)
    return response
