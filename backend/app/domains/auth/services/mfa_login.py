"""MFA steps of password login and refresh (0.9.0, R09-02).

After a correct password, :func:`login_gate` decides whether login opens a session (possibly
with an enrolment due date during the grace period), asks for a second factor, or requires
enrolment. :func:`check_refresh` applies the same rules to an existing session, so no login
path (password, refresh, organisation switch) skips the challenge.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID

from fastapi import HTTPException, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.mfa_policy_check import sso_exempts
from app.core.config import settings
from app.core.logging import get_logger
from app.core.metrics_auth import record_mfa_event
from app.domains.auth.schemas.auth import AuthMfaChallengeResponse
from app.domains.auth.schemas.one_time_tokens import OneTimeTokenPurpose
from app.domains.auth.services import one_time_tokens
from app.domains.auth.services.login_policy import MfaEnforcement, load_policy
from app.domains.auth.services.mfa_service import MfaService
from app.interfaces.http.auth_common import _ip_address_from_request, _record_auth_audit
from app.models.auth_session import AuthRefreshSession
from app.models.organization_member import OrganizationMember
from app.models.user import User

_logger = get_logger("events.auth.mfa")
_mfa_service = MfaService()


@dataclass(frozen=True)
class LoginGate:
    challenge: AuthMfaChallengeResponse | None = None
    enrolment_due_at: datetime | None = None


def mfa_error(status_code: int, code: str, message: str) -> HTTPException:
    return HTTPException(status_code=status_code, detail={"code": code, "message": message})


async def _issue_login_token(
    db_session: AsyncSession,
    *,
    purpose: OneTimeTokenPurpose,
    user: User,
    organization_id: UUID,
    request: Request,
) -> str:
    return await one_time_tokens.issue(
        db_session,
        purpose=purpose,
        user_id=user.id,
        organization_id=organization_id,
        ttl_seconds=settings.auth_mfa_challenge_ttl_seconds,
        max_attempts=settings.auth_mfa_max_attempts,
        created_ip=_ip_address_from_request(request),
    )


async def login_gate(
    db_session: AsyncSession,
    *,
    user: User,
    membership: OrganizationMember,
    request: Request,
) -> LoginGate:
    if not settings.auth_mfa_enabled:
        return LoginGate()
    organization_id = membership.organization_id
    if await _mfa_service.has_active_factor(db_session, user.id):
        token = await _issue_login_token(
            db_session,
            purpose=OneTimeTokenPurpose.mfa_challenge,
            user=user,
            organization_id=organization_id,
            request=request,
        )
        await _audit_gate(db_session, user, organization_id, request, "auth.login.mfa_challenge")
        record_mfa_event("challenge_issued")
        return LoginGate(
            challenge=AuthMfaChallengeResponse(
                challenge_token=token, expires_in=settings.auth_mfa_challenge_ttl_seconds
            )
        )
    policy = await load_policy(db_session, organization_id)
    enforcement = policy.enforcement(datetime.now(UTC))
    if enforcement is MfaEnforcement.enforced:
        token = await _issue_login_token(
            db_session,
            purpose=OneTimeTokenPurpose.mfa_enrolment,
            user=user,
            organization_id=organization_id,
            request=request,
        )
        await _audit_gate(
            db_session, user, organization_id, request, "auth.login.mfa_enrolment_required"
        )
        record_mfa_event("policy_blocked", "blocked")
        _logger.info(
            "auth.mfa.policy_blocked",
            organization_id=str(organization_id),
            user_id=str(user.id),
            surface="login",
        )
        return LoginGate(
            challenge=AuthMfaChallengeResponse(
                challenge_token=token,
                methods=["totp"],
                expires_in=settings.auth_mfa_challenge_ttl_seconds,
                enrolment_required=True,
            )
        )
    if enforcement is MfaEnforcement.grace:
        return LoginGate(enrolment_due_at=policy.enrolment_due_at())
    return LoginGate()


async def _audit_gate(
    db_session: AsyncSession,
    user: User,
    organization_id: UUID,
    request: Request,
    action: str,
) -> None:
    await _record_auth_audit(
        db_session,
        organization_id=organization_id,
        user_id=user.id,
        action=action,
        request=request,
        metadata={
            "status_code": status.HTTP_200_OK,
            "result": "pending",
            "severity": "info",
        },
    )


async def check_refresh(
    db_session: AsyncSession,
    *,
    session_record: AuthRefreshSession,
    user: User,
    organization_id: UUID,
) -> None:
    """Refuse refresh for a session that skipped a required second factor.

    401 ``mfa_required``: the user has a factor but this session never passed it.
    403 ``mfa_enrolment_required``: the organisation requires MFA past its grace period and
    the user has no factor. SSO sessions defer to the identity provider, only in the
    organisation whose SSO opened them (1.0.0, B1).
    """
    if not settings.auth_mfa_enabled or sso_exempts(
        session_record.auth_method,
        session_record.sso_organization_id,
        organization_id,
        session_organization_id=session_record.organization_id,
    ):
        return
    if session_record.mfa_verified_at is not None:
        return
    if await _mfa_service.has_active_factor(db_session, user.id):
        raise mfa_error(
            status.HTTP_401_UNAUTHORIZED,
            "mfa_required",
            "Sign in again with your second factor.",
        )
    policy = await load_policy(db_session, organization_id)
    if policy.enforcement(datetime.now(UTC)) is MfaEnforcement.enforced:
        record_mfa_event("policy_blocked", "blocked")
        _logger.info(
            "auth.mfa.policy_blocked",
            organization_id=str(organization_id),
            user_id=str(user.id),
            surface="refresh",
        )
        raise mfa_error(
            status.HTTP_403_FORBIDDEN,
            "mfa_enrolment_required",
            "This organization requires multi-factor authentication. Sign in to set it up.",
        )
