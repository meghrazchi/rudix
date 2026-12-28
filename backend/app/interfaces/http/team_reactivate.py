"""``POST /team/members/{member_id}/reactivate``: the way back from a deactivated account."""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import require_permission
from app.auth.models import AuthenticatedPrincipal
from app.auth.step_up import require_step_up
from app.core.logging import get_logger
from app.db.session import get_db_session
from app.domains.email.account.queue import send_queued_emails
from app.domains.team.repositories.team import TeamRepository
from app.domains.team.schemas.team import TeamMemberDetailResponse
from app.domains.team.services.reactivation import reactivate_member
from app.domains.team.services.role_grants import ensure_may_act_on
from app.interfaces.http.team import _to_member_detail_response
from app.models.permissions import PermissionType

router = APIRouter(prefix="/team", tags=["team"])
_team = TeamRepository()
_logger = get_logger("events.team")


def _uuid_or_404(value: str | None) -> UUID:
    try:
        return UUID(str(value))
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Member not found"
        ) from exc


@router.post(
    "/members/{member_id}/reactivate",
    response_model=TeamMemberDetailResponse,
    dependencies=[Depends(require_step_up("team.member.reactivate"))],
)
async def reactivate_team_member(
    member_id: str,
    request: Request,
    principal: Annotated[
        AuthenticatedPrincipal, Depends(require_permission(PermissionType.team_manage))
    ],
    db_session: Annotated[AsyncSession, Depends(get_db_session)],
) -> TeamMemberDetailResponse:
    """Repeating the call for an active member changes nothing and sends no email."""
    member = await _team.get_member(
        db_session,
        member_id=_uuid_or_404(member_id),
        organization_id=_uuid_or_404(principal.organization_id),
    )
    if member is None or member.user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Member not found")
    await ensure_may_act_on(db_session, principal=principal, member=member)
    changed = await reactivate_member(
        db_session,
        member=member,
        user=member.user,
        actor_user_id=UUID(principal.user_id),
        request_id=getattr(request.state, "request_id", None),
    )
    if changed:
        await db_session.commit()
        await send_queued_emails(db_session)
        _logger.info(
            "team.member.reactivated",
            organization_id=principal.organization_id,
            user_id=principal.user_id,
            member_id=str(member.id),
            status_code=status.HTTP_200_OK,
        )
    return _to_member_detail_response(member)
