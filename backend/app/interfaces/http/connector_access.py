"""Source access of a connection: the report and the policy (C0a). Owners and admins only."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import require_roles
from app.auth.models import AuthenticatedPrincipal
from app.db.session import get_db_session
from app.domains.connectors.schemas.access import SourceAccessPolicy
from app.domains.connectors.services.access_report import (
    AccessReport,
    ConnectionNotFoundError,
    SourceAccessService,
)
from app.interfaces.http.connectors import (
    _ADMIN_ROLES,
    _org_id,
    _require_connector_platform_enabled,
    _user_id,
)

router = APIRouter(
    prefix="/connectors",
    tags=["connectors"],
    dependencies=[Depends(_require_connector_platform_enabled)],
)
_service = SourceAccessService()


class MemberAccessResponse(BaseModel):
    user_id: str
    name: str | None
    email: str
    readable_documents: int


class DocumentsByModeResponse(BaseModel):
    public_in_source: int
    restricted: int
    unknown: int


class SourceAccessReportResponse(BaseModel):
    connection_id: str
    policy: SourceAccessPolicy
    documents: int
    documents_by_mode: DocumentsByModeResponse
    people: int
    people_matched: int
    groups: int
    groups_never_read: int
    oldest_group_read_at: datetime | None
    members: list[MemberAccessResponse]
    members_total: int
    offers_links: bool = Field(description="Members can link their own account of the source.")
    people_linked: int = Field(description="Members who linked their own account of the source.")


class SourceAccessPolicyRequest(BaseModel):
    policy: SourceAccessPolicy


class SourceAccessPolicyResponse(BaseModel):
    connection_id: str
    policy: SourceAccessPolicy


def _not_found(exc: ConnectionNotFoundError) -> HTTPException:
    return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))


def _report_response(connection_id: UUID, report: AccessReport) -> SourceAccessReportResponse:
    return SourceAccessReportResponse(
        connection_id=str(connection_id),
        policy=SourceAccessPolicy(report.policy),
        documents=report.documents,
        documents_by_mode=DocumentsByModeResponse(**report.documents_by_mode),
        people=report.people,
        people_matched=report.people_matched,
        groups=report.groups,
        groups_never_read=report.groups_never_read,
        oldest_group_read_at=report.oldest_group_read_at,
        members=[
            MemberAccessResponse(
                user_id=str(member.user_id),
                name=member.name,
                email=member.email,
                readable_documents=member.readable_documents,
            )
            for member in report.members
        ],
        members_total=report.members_total,
        people_linked=report.people_linked,
        offers_links=report.offers_links,
    )


@router.get("/{connection_id}/source-access", response_model=SourceAccessReportResponse)
async def get_source_access(
    connection_id: UUID,
    principal: Annotated[AuthenticatedPrincipal, Depends(require_roles(*_ADMIN_ROLES))],
    db_session: Annotated[AsyncSession, Depends(get_db_session)],
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> SourceAccessReportResponse:
    """How many of the connection's documents each member can see in the source."""
    try:
        report = await _service.report(
            db_session,
            organization_id=_org_id(principal),
            connection_id=connection_id,
            limit=limit,
            offset=offset,
        )
    except ConnectionNotFoundError as exc:
        raise _not_found(exc) from exc
    return _report_response(connection_id, report)


@router.put("/{connection_id}/source-access", response_model=SourceAccessPolicyResponse)
async def set_source_access(
    connection_id: UUID,
    payload: SourceAccessPolicyRequest,
    principal: Annotated[AuthenticatedPrincipal, Depends(require_roles(*_ADMIN_ROLES))],
    db_session: Annotated[AsyncSession, Depends(get_db_session)],
) -> SourceAccessPolicyResponse:
    """Follow the source's permissions, only record them, or open the source to everyone."""
    try:
        await _service.set_policy(
            db_session,
            organization_id=_org_id(principal),
            connection_id=connection_id,
            policy=payload.policy,
            user_id=_user_id(principal),
        )
    except ConnectionNotFoundError as exc:
        raise _not_found(exc) from exc
    await db_session.commit()
    return SourceAccessPolicyResponse(connection_id=str(connection_id), policy=payload.policy)
