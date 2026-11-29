"""Reset a user's MFA: owner action or operator script (0.9.0, R09-02).

Deletes the user's factors and recovery codes, revokes every session and pending MFA token,
writes ``auth.mfa.reset_by_owner`` (actor ``owner`` or ``operator-script``), and queues a
security alert to the user. The caller commits.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Literal
from uuid import UUID

from fastapi import Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.session_repository import AuthSessionRepository
from app.core.config import settings
from app.domains.auth.schemas.one_time_tokens import OneTimeTokenPurpose
from app.domains.auth.services import one_time_tokens
from app.domains.auth.services.mfa_service import MfaService
from app.interfaces.http.auth_common import _record_auth_audit
from app.models.user import User

_MFA_TOKEN_PURPOSES = (
    OneTimeTokenPurpose.mfa_challenge,
    OneTimeTokenPurpose.mfa_enrolment,
    OneTimeTokenPurpose.step_up,
)
_REASON_MAX = 500

_sessions = AuthSessionRepository()
_mfa = MfaService()


@dataclass(frozen=True)
class ResetOutcome:
    factors_removed: int
    sessions_revoked: int


def _send_alert(user: User, organization_id: UUID, *, now: datetime) -> None:
    from app.workers.email_tasks import dispatch_email

    base_url = str(settings.frontend_base_url).rstrip("/")
    dispatch_email(
        organization_id=str(organization_id),
        user_id=str(user.id),
        recipient_email=user.email,
        event_type="security_alert",
        template_name="security_alert.html",
        subject="Your Rudix multi-factor authentication was reset",
        template_context={
            "recipient_name": user.display_name,
            "alert_message": (
                "Multi-factor authentication was reset for your account by a workspace owner. "
                "You were signed out everywhere; set it up again after you sign in."
            ),
            "occurred_at": now.strftime("%Y-%m-%d %H:%M"),
            "action_url": f"{base_url}/settings?tab=security",
        },
    )


async def reset_user_mfa(
    db_session: AsyncSession,
    *,
    user: User,
    organization_id: UUID,
    actor_user_id: UUID | None,
    actor: Literal["owner", "operator-script"],
    reason: str,
    request: Request | None,
    now: datetime,
) -> ResetOutcome:
    removed = await _mfa.owner_reset(db_session, target_user_id=user.id)
    revoked = await _sessions.mark_user_sessions_revoked(
        db_session, user_id=user.id, revoked_at=now, reason="mfa_reset"
    )
    for purpose in _MFA_TOKEN_PURPOSES:
        await one_time_tokens.revoke_for_user(db_session, user_id=user.id, purpose=purpose)
    await _record_auth_audit(
        db_session,
        organization_id=organization_id,
        user_id=actor_user_id,
        action="auth.mfa.reset_by_owner",
        request=request,
        metadata={
            "status_code": 200,
            "result": "success",
            "severity": "warning",
            "actor": actor,
            "target_user_id": str(user.id),
            "reason": reason.strip()[:_REASON_MAX],
            "factors_removed": removed,
            "sessions_revoked": revoked,
        },
    )
    _send_alert(user, organization_id, now=now)
    return ResetOutcome(factors_removed=removed, sessions_revoked=revoked)
