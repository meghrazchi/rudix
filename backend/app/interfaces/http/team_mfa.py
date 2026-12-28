"""Owner reset of a member's MFA (0.9.0, R09-02).

``POST /team/members/{member_id}/mfa/reset``: owners only, with the owner's own step-up when
enrolled. Removes the member's factors and recovery codes, revokes their sessions and pending
MFA tokens, writes ``auth.mfa.reset_by_owner``, and emails the member.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import get_current_principal, require_roles
from app.auth.models import AuthenticatedPrincipal
from app.auth.step_up import require_step_up
from app.db.session import get_db_session
from app.domains.auth.schemas.mfa import TeamMemberMfaResetRequest, TeamMemberMfaResetResponse
from app.domains.auth.services.mfa_reset import reset_user_mfa
from app.domains.email.account.queue import send_queued_emails
from app.domains.team.repositories.team import TeamRepository
from app.models.enums import OrganizationRole

router = APIRouter(prefix="/team", tags=["team"])
_team = TeamRepository()


def _uuid_or_404(value: str | None) -> UUID:
    try:
        return UUID(str(value))
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Member not found"
        ) from exc


@router.post(
    "/members/{member_id}/mfa/reset",
    response_model=TeamMemberMfaResetResponse,
    dependencies=[
        Depends(require_roles(OrganizationRole.owner)),
        Depends(require_step_up("team.member.mfa_reset")),
    ],
)
async def reset_member_mfa(
    member_id: str,
    payload: TeamMemberMfaResetRequest,
    request: Request,
    principal: Annotated[AuthenticatedPrincipal, Depends(get_current_principal)],
    db_session: Annotated[AsyncSession, Depends(get_db_session)],
) -> TeamMemberMfaResetResponse:
    organization_id = _uuid_or_404(principal.organization_id)
    member = await _team.get_member(
        db_session, member_id=_uuid_or_404(member_id), organization_id=organization_id
    )
    if member is None or member.user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Member not found")
    if str(member.user_id) == principal.user_id:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "mfa_reset_self",
                "message": "Use your own security settings to change your MFA.",
            },
        )
    outcome = await reset_user_mfa(
        db_session,
        user=member.user,
        organization_id=organization_id,
        actor_user_id=UUID(principal.user_id),
        actor="owner",
        reason=payload.reason,
        request=request,
        now=datetime.now(UTC),
    )
    await db_session.commit()
    await send_queued_emails(db_session)
    return TeamMemberMfaResetResponse(
        member_id=str(member.id),
        user_id=str(member.user_id),
        factors_removed=outcome.factors_removed,
        sessions_revoked=outcome.sessions_revoked,
    )
