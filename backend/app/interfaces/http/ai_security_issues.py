"""Issue routes (1.9.0, R19-04): list, detail, timeline, triage.

Opening an issue names the actor and is audited; asking for text needs
``ai_security:view_content`` on top and is audited too.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.ai_security.issue_alerts import publish_issue_change
from app.application.ai_security.timeline import build_timeline
from app.auth.dependencies import require_permission
from app.auth.models import AuthenticatedPrincipal
from app.db.session import get_db_session
from app.domains.ai_security.repositories.issues import IssueFilters
from app.domains.ai_security.schemas.issues import (
    IssueDetail,
    IssueListResponse,
    IssueNote,
    IssueNoteRequest,
    IssueUpdateRequest,
    TimelineResponse,
)
from app.domains.ai_security.services.issue_service import IssueService
from app.interfaces.http.ai_security_common import (
    http_errors,
    organization_uuid,
    request_id,
    user_uuid,
)
from app.models.ai_security import IssueSeverity, IssueSource, IssueStatus, ThreatType
from app.models.permissions import PermissionType

router = APIRouter(prefix="/ai-security/issues", tags=["ai-security"])
_service = IssueService()

_Viewer = Annotated[
    AuthenticatedPrincipal, Depends(require_permission(PermissionType.ai_security_view))
]
_Manager = Annotated[
    AuthenticatedPrincipal, Depends(require_permission(PermissionType.ai_security_manage))
]
_require_content = require_permission(PermissionType.ai_security_view_content)
_Session = Annotated[AsyncSession, Depends(get_db_session)]


@router.get("", response_model=IssueListResponse)
async def list_issues(
    principal: _Viewer,
    session: _Session,
    issue_status: Annotated[list[IssueStatus] | None, Query(alias="status", max_length=4)] = None,
    severity: Annotated[list[IssueSeverity] | None, Query(max_length=4)] = None,
    threat_type: Annotated[ThreatType | None, Query()] = None,
    policy_id: Annotated[UUID | None, Query()] = None,
    source: Annotated[IssueSource | None, Query()] = None,
    seen_from: Annotated[datetime | None, Query()] = None,
    seen_to: Annotated[datetime | None, Query()] = None,
    cursor: Annotated[str | None, Query(max_length=1024)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> IssueListResponse:
    """Newest activity first. The actor is a pseudonym here (D27)."""
    return await _service.list_issues(
        session,
        organization_id=organization_uuid(principal),
        filters=IssueFilters(
            statuses=[item.value for item in issue_status or ()],
            severities=[item.value for item in severity or ()],
            threat_type=threat_type.value if threat_type else None,
            policy_id=policy_id,
            source=source.value if source else None,
            seen_from=seen_from,
            seen_to=seen_to,
        ),
        cursor=cursor,
        limit=limit,
    )


@router.get("/{issue_id}", response_model=IssueDetail)
async def get_issue(
    request: Request, issue_id: UUID, principal: _Viewer, session: _Session
) -> IssueDetail:
    with http_errors():
        response = await _service.open_issue(
            session,
            principal=principal,
            organization_id=organization_uuid(principal),
            user_id=user_uuid(principal),
            issue_id=issue_id,
            request_id=request_id(request),
        )
    await session.commit()
    return response


@router.get("/{issue_id}/timeline", response_model=TimelineResponse)
async def get_issue_timeline(
    request: Request,
    issue_id: UUID,
    principal: _Viewer,
    session: _Session,
    include_content: Annotated[bool, Query()] = False,
    cursor: Annotated[str | None, Query(max_length=1024)] = None,
    limit: Annotated[int, Query(ge=1, le=50)] = 50,
) -> TimelineResponse:
    if include_content:
        await _require_content(request, principal, session)
    with http_errors():
        response = await build_timeline(
            session,
            principal=principal,
            organization_id=organization_uuid(principal),
            user_id=user_uuid(principal),
            issue_id=issue_id,
            cursor=cursor,
            limit=limit,
            include_content=include_content,
            request_id=request_id(request),
        )
    await session.commit()
    return response


@router.patch("/{issue_id}", response_model=IssueDetail)
async def update_issue(
    request: Request,
    issue_id: UUID,
    payload: IssueUpdateRequest,
    principal: _Manager,
    session: _Session,
) -> IssueDetail:
    with http_errors():
        response = await _service.update_issue(
            session,
            principal=principal,
            organization_id=organization_uuid(principal),
            user_id=user_uuid(principal),
            issue_id=issue_id,
            payload=payload,
            request_id=request_id(request),
        )
        issue = await _service.require(
            session, organization_id=organization_uuid(principal), issue_id=issue_id
        )
    publish_issue_change(session, issue)
    await session.commit()
    return response


@router.post("/{issue_id}/notes", response_model=IssueNote, status_code=status.HTTP_201_CREATED)
async def add_issue_note(
    request: Request,
    issue_id: UUID,
    payload: IssueNoteRequest,
    principal: _Manager,
    session: _Session,
) -> IssueNote:
    with http_errors():
        response = await _service.add_note(
            session,
            organization_id=organization_uuid(principal),
            user_id=user_uuid(principal),
            issue_id=issue_id,
            payload=payload,
            request_id=request_id(request),
        )
    await session.commit()
    return response
