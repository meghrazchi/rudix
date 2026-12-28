"""Reset a user's MFA: owner action or operator script (0.9.0, R09-02).

Deletes the user's factors and recovery codes, revokes every session and pending MFA token,
writes ``auth.mfa.reset_by_owner`` (actor ``owner`` or ``operator-script``), and queues an
email to the user in the same transaction. The caller commits, then calls
``send_queued_emails``.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Literal
from uuid import UUID

from fastapi import Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.session_repository import AuthSessionRepository
from app.domains.auth.schemas.one_time_tokens import OneTimeTokenPurpose
from app.domains.auth.services import one_time_tokens
from app.domains.auth.services.mfa_service import MfaService
from app.domains.email.account.queue import queue_account_email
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
    await queue_account_email(
        db_session,
        "mfa_reset",
        organization_id=organization_id,
        user_id=user.id,
        actor_id=actor_user_id,
    )
    return ResetOutcome(factors_removed=removed, sessions_revoked=revoked)
