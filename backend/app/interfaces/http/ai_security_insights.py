"""Insight routes (1.9.0, R19-08): counts per day, never a person or a document."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import require_permission
from app.auth.models import AuthenticatedPrincipal
from app.db.session import get_db_session
from app.domains.ai_security.schemas.insights import (
    AgentsResponse,
    TopicsResponse,
    TrendsResponse,
)
from app.domains.ai_security.services.insight_service import InsightService
from app.interfaces.http.ai_security_common import organization_uuid
from app.models.permissions import PermissionType

router = APIRouter(prefix="/ai-security/insights", tags=["ai-security"])
_service = InsightService()

_Viewer = Annotated[
    AuthenticatedPrincipal, Depends(require_permission(PermissionType.ai_security_view))
]
_Session = Annotated[AsyncSession, Depends(get_db_session)]
# The period ends today (UTC).
_Days = Annotated[int, Query(ge=7, le=365)]


@router.get("/trends", response_model=TrendsResponse)
async def issue_trends(principal: _Viewer, session: _Session, days: _Days = 30) -> TrendsResponse:
    """Issues by the day they were opened and by threat type."""
    return await _service.trends(session, organization_id=organization_uuid(principal), days=days)


@router.get("/topics", response_model=TopicsResponse)
async def topic_trends(principal: _Viewer, session: _Session, days: _Days = 30) -> TopicsResponse:
    """Restricted topics in answers and outgoing content, by confidence."""
    return await _service.topics(session, organization_id=organization_uuid(principal), days=days)


@router.get("/agents", response_model=AgentsResponse)
async def issues_by_agent(
    principal: _Viewer, session: _Session, days: _Days = 30
) -> AgentsResponse:
    """Issues by who acted, with the policies each violated."""
    return await _service.agents(session, organization_id=organization_uuid(principal), days=days)
