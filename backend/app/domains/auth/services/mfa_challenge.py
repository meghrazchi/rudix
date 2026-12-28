"""Login-time MFA flows driven by a challenge token (0.9.0, R09-02).

``complete_challenge`` finishes a password login for a user with a factor;
``start_login_enrolment`` and ``complete_login_enrolment`` let a member whose organisation
requires MFA enrol before the first session. Tokens are bound to the user and organisation
chosen at login; a wrong code counts against the token (``max_attempts``) and the account
lockout. The token is consumed only together with the successful step, in one transaction.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime

from fastapi import Request, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.repository import AuthRepository
from app.auth.session_repository import AuthSessionRepository
from app.core.config import settings
from app.domains.auth.repositories.one_time_tokens import OneTimeTokenRepository
from app.domains.auth.schemas.auth import AuthSessionResponse
from app.domains.auth.schemas.one_time_tokens import OneTimeTokenPurpose
from app.domains.auth.services import lockout, one_time_tokens
from app.domains.auth.services.mfa_service import EnrolmentStart, MfaError, MfaService
from app.domains.auth.services.session_issuer import IssuedSession, issue_session
from app.domains.email.account.queue import (
    queue_account_email,
    queue_account_locked,
    send_queued_emails,
)
from app.domains.portability.services import org_lifecycle
from app.interfaces.http.auth_common import _password_hasher, _record_auth_audit
from app.models.auth_one_time_token import AuthOneTimeToken
from app.models.organization_member import OrganizationMember
from app.models.user import User

_users = AuthRepository()
_sessions = AuthSessionRepository()
_tokens = OneTimeTokenRepository()
_mfa = MfaService()


def invalid_token_error() -> MfaError:
    return MfaError(
        "invalid_or_expired_token",
        "This sign-in step expired. Sign in again.",
        status_code=status.HTTP_400_BAD_REQUEST,
    )


@dataclass(frozen=True)
class ChallengeContext:
    token: AuthOneTimeToken
    user: User
    membership: OrganizationMember


async def load_challenge(
    db_session: AsyncSession, *, raw_token: str, purpose: OneTimeTokenPurpose
) -> ChallengeContext:
    """Resolve a usable token (not consumed) to its user and bound membership."""
    token = await _tokens.find_usable(
        db_session,
        token_hash=one_time_tokens.hash_token(raw_token),
        purpose=purpose.value,
        now=one_time_tokens.clock(),
    )
    if token is None or token.user_id is None or token.organization_id is None:
        raise invalid_token_error()
    user = await _users.get_user_by_id(db_session, user_id=token.user_id)
    if user is None or not user.is_active:
        raise invalid_token_error()
    membership = next(
        (
            m
            for m in org_lifecycle.selectable_memberships(user.memberships)
            if m.organization_id == token.organization_id
        ),
        None,
    )
    if membership is None:
        raise invalid_token_error()
    if lockout.is_account_locked(user):
        raise MfaError("account_locked", "Account is temporarily locked", status_code=423)
    return ChallengeContext(token=token, user=user, membership=membership)


def session_response(ctx: ChallengeContext, issued: IssuedSession) -> dict[str, object]:
    organization = ctx.membership.organization
    return {
        "access_token": issued.access_token,
        "expires_in": settings.app_auth_access_token_ttl_seconds,
        "user_id": str(ctx.user.id),
        "email": ctx.user.email,
        "role": ctx.membership.role,
        "organization_id": str(ctx.membership.organization_id),
        "organization_name": organization.name if organization is not None else None,
        "session_id": str(issued.session_id),
    }


async def _count_failure(
    db_session: AsyncSession,
    *,
    ctx: ChallengeContext,
    raw_token: str,
    purpose: OneTimeTokenPurpose,
    request: Request,
    action: str,
) -> None:
    await one_time_tokens.record_failed_attempt(db_session, purpose=purpose, raw_token=raw_token)
    locked = lockout.is_account_locked(ctx.user)
    await _record_auth_audit(
        db_session,
        organization_id=ctx.membership.organization_id,
        user_id=ctx.user.id,
        action=action,
        request=request,
        metadata={
            "status_code": status.HTTP_400_BAD_REQUEST,
            "result": "failure",
            "severity": "warning",
            "reason": "account_locked" if locked else "invalid_mfa_code",
        },
    )
    await db_session.commit()


async def _consume(
    db_session: AsyncSession, *, ctx: ChallengeContext, raw_token: str, purpose: OneTimeTokenPurpose
) -> None:
    consumed = await one_time_tokens.consume(
        db_session, purpose=purpose, raw_token=raw_token, user_id=ctx.user.id
    )
    if consumed is None:  # a concurrent request used it first
        await db_session.rollback()
        raise invalid_token_error()


async def complete_challenge(
    db_session: AsyncSession,
    *,
    request: Request,
    response: Response,
    ctx: ChallengeContext,
    raw_token: str,
    code: str | None,
    recovery_code: str | None,
) -> AuthSessionResponse:
    now = datetime.now(UTC)
    purpose = OneTimeTokenPurpose.mfa_challenge
    try:
        result = await _mfa.verify_second_factor(
            db_session, user=ctx.user, code=code, recovery_code=recovery_code, now=now
        )
    except MfaError as exc:
        if exc.code == "invalid_mfa_code":
            await _count_failure(
                db_session,
                ctx=ctx,
                raw_token=raw_token,
                purpose=purpose,
                request=request,
                action="auth.login.mfa_failed",
            )
        raise
    await _consume(db_session, ctx=ctx, raw_token=raw_token, purpose=purpose)
    lockout.reset_failed_login_state(ctx.user)
    issued = await issue_session(
        db_session,
        request=request,
        response=response,
        user=ctx.user,
        membership=ctx.membership,
        mfa_verified_at=now,
        audit_metadata={"mfa_method": result.method},
    )
    await db_session.commit()
    return AuthSessionResponse.model_validate(session_response(ctx, issued))


async def start_login_enrolment(
    db_session: AsyncSession, *, ctx: ChallengeContext
) -> EnrolmentStart:
    started = await _mfa.start_enrolment(
        db_session,
        user=ctx.user,
        password=None,
        password_hasher=_password_hasher,
        require_password=False,
    )
    await db_session.commit()
    return started


async def complete_login_enrolment(
    db_session: AsyncSession,
    *,
    request: Request,
    response: Response,
    ctx: ChallengeContext,
    raw_token: str,
    code: str,
) -> tuple[dict[str, object], list[str]]:
    now = datetime.now(UTC)
    purpose = OneTimeTokenPurpose.mfa_enrolment
    try:
        codes = await _mfa.confirm_enrolment(db_session, user=ctx.user, code=code, now=now)
    except MfaError as exc:
        if exc.code == "invalid_mfa_code":
            if lockout.register_failed_attempt(ctx.user):
                await queue_account_locked(db_session, ctx.user)
            await _count_failure(
                db_session,
                ctx=ctx,
                raw_token=raw_token,
                purpose=purpose,
                request=request,
                action="auth.mfa.enrolment_failed",
            )
        raise
    await _consume(db_session, ctx=ctx, raw_token=raw_token, purpose=purpose)
    await _sessions.mark_user_sessions_revoked(
        db_session, user_id=ctx.user.id, revoked_at=now, reason="mfa_enrolled"
    )
    lockout.reset_failed_login_state(ctx.user)
    await _record_auth_audit(
        db_session,
        organization_id=ctx.membership.organization_id,
        user_id=ctx.user.id,
        action="auth.mfa.enrolled",
        request=request,
        metadata={"status_code": 200, "result": "success", "severity": "info", "surface": "login"},
    )
    await queue_account_email(
        db_session,
        "mfa_enabled",
        organization_id=ctx.membership.organization_id,
        user_id=ctx.user.id,
    )
    issued = await issue_session(
        db_session,
        request=request,
        response=response,
        user=ctx.user,
        membership=ctx.membership,
        mfa_verified_at=now,
        audit_metadata={"mfa_method": "totp", "mfa_enrolled": True},
    )
    await db_session.commit()
    await send_queued_emails(db_session)
    return session_response(ctx, issued), codes
