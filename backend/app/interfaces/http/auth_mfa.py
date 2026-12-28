"""``/auth/mfa``: TOTP enrolment, login challenge, step-up, recovery codes (0.9.0, R09-02).

``public_router`` holds the login-time routes (the caller has a challenge token, no session);
``router`` the routes of a signed-in user. Errors answer ``{"code", "message"}`` under
``detail`` with the codes of ``MfaErrorResponse``. Codes, secrets, and tokens are never
logged or written to audit metadata.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, NoReturn
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import get_current_principal
from app.auth.identity_authority import require_identity_authority
from app.auth.models import AuthenticatedPrincipal
from app.auth.repository import AuthRepository
from app.auth.session_repository import AuthSessionRepository
from app.auth.step_up import is_exempt, require_step_up
from app.core.config import settings
from app.core.metrics_auth import record_mfa_event
from app.db.session import get_db_session
from app.domains.auth.schemas.auth import AuthSessionResponse
from app.domains.auth.schemas.mfa import (
    MfaConfirmRequest,
    MfaDisableResponse,
    MfaEnrollRequest,
    MfaEnrollResponse,
    MfaEnrolmentCompleteResponse,
    MfaEnrolmentConfirmRequest,
    MfaEnrolmentStartRequest,
    MfaErrorResponse,
    MfaRecoveryCodesResponse,
    MfaStatusResponse,
    MfaStepUpRequest,
    MfaStepUpResponse,
    MfaVerifyRequest,
)
from app.domains.auth.schemas.one_time_tokens import OneTimeTokenPurpose
from app.domains.auth.services import lockout, mfa_challenge, one_time_tokens
from app.domains.auth.services.login_policy import MfaEnforcement, load_policies, load_policy
from app.domains.auth.services.mfa_service import MfaError, MfaService
from app.domains.email.account.queue import queue_account_email, send_queued_emails
from app.interfaces.http.auth_common import (
    _enforce_auth_rate_limit,
    _password_hasher,
    _record_auth_audit,
)
from app.models.user import User

public_router = APIRouter(prefix="/auth/mfa", tags=["auth-mfa"])
router = APIRouter(prefix="/auth/mfa", tags=["auth-mfa"])

_RESPONSES: dict[int | str, dict[str, object]] = {
    status.HTTP_400_BAD_REQUEST: {"model": MfaErrorResponse},
    status.HTTP_403_FORBIDDEN: {"model": MfaErrorResponse},
    status.HTTP_409_CONFLICT: {"model": MfaErrorResponse},
    # 1.0.0 (B1): ``mfa_unavailable`` when a stored secret cannot be used (key mismatch).
    status.HTTP_503_SERVICE_UNAVAILABLE: {"model": MfaErrorResponse},
}
_users = AuthRepository()
_sessions = AuthSessionRepository()
_mfa = MfaService()


def _raise(exc: MfaError) -> NoReturn:
    raise HTTPException(
        status_code=exc.status_code, detail={"code": exc.code, "message": exc.message}
    ) from exc


async def _limit(action: str, key: str) -> None:
    await _enforce_auth_rate_limit(
        action=action,
        key_parts=[key],
        limit=settings.rate_limit_auth_login_requests,
        window_seconds=settings.rate_limit_window_seconds,
    )


async def _limit_token(action: str, raw_token: str) -> None:
    await _limit(action, one_time_tokens.hash_token(raw_token))


def _org_uuid(principal: AuthenticatedPrincipal) -> UUID | None:
    try:
        return UUID(principal.organization_id) if principal.organization_id else None
    except ValueError:
        return None


async def _app_user(db_session: AsyncSession, principal: AuthenticatedPrincipal) -> User:
    if is_exempt(principal):
        _raise(
            MfaError(
                "mfa_unavailable",
                "Multi-factor authentication is managed outside Rudix for this account.",
                status_code=status.HTTP_409_CONFLICT,
            )
        )
    user = await _users.get_user_by_id(db_session, user_id=UUID(principal.user_id))
    if user is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Unknown principal")
    return user


async def _audit(
    db_session: AsyncSession,
    principal: AuthenticatedPrincipal,
    request: Request,
    action: str,
    *,
    result: str = "success",
    extra: dict[str, object] | None = None,
) -> None:
    await _record_auth_audit(
        db_session,
        organization_id=_org_uuid(principal),
        user_id=UUID(principal.user_id),
        action=action,
        request=request,
        metadata={
            "status_code": 200 if result == "success" else 400,
            "result": result,
            "severity": "info" if result == "success" else "warning",
            **(extra or {}),
        },
    )


async def _commit_and_tell(
    db_session: AsyncSession, principal: AuthenticatedPrincipal, kind: str | None
) -> None:
    """Commit the change and email the user about it (``None``: nothing changed)."""
    if kind is not None:
        await queue_account_email(
            db_session,
            kind,
            organization_id=_org_uuid(principal),
            user_id=UUID(principal.user_id),
        )
    await db_session.commit()
    await send_queued_emails(db_session)


# ── Login-time routes (challenge token, no session) ──────────────────────────


@public_router.post("/verify", response_model=AuthSessionResponse, responses=_RESPONSES)
async def verify_challenge(
    payload: MfaVerifyRequest,
    request: Request,
    response: Response,
    db_session: Annotated[AsyncSession, Depends(get_db_session)],
) -> AuthSessionResponse:
    await _limit_token("mfa_verify", payload.challenge_token)
    try:
        ctx = await mfa_challenge.load_challenge(
            db_session,
            raw_token=payload.challenge_token,
            purpose=OneTimeTokenPurpose.mfa_challenge,
        )
        await _limit("mfa_verify_user", str(ctx.user.id))
        return await mfa_challenge.complete_challenge(
            db_session,
            request=request,
            response=response,
            ctx=ctx,
            raw_token=payload.challenge_token,
            code=payload.code,
            recovery_code=payload.recovery_code,
        )
    except MfaError as exc:
        _raise(exc)


@public_router.post("/enrolment/start", response_model=MfaEnrollResponse, responses=_RESPONSES)
async def start_login_enrolment(
    payload: MfaEnrolmentStartRequest,
    db_session: Annotated[AsyncSession, Depends(get_db_session)],
) -> MfaEnrollResponse:
    await _limit_token("mfa_enrolment", payload.challenge_token)
    try:
        ctx = await mfa_challenge.load_challenge(
            db_session,
            raw_token=payload.challenge_token,
            purpose=OneTimeTokenPurpose.mfa_enrolment,
        )
        started = await mfa_challenge.start_login_enrolment(db_session, ctx=ctx)
    except MfaError as exc:
        _raise(exc)
    return MfaEnrollResponse(
        secret=started.secret, otpauth_uri=started.otpauth_uri, expires_in=started.expires_in
    )


@public_router.post(
    "/enrolment/confirm", response_model=MfaEnrolmentCompleteResponse, responses=_RESPONSES
)
async def confirm_login_enrolment(
    payload: MfaEnrolmentConfirmRequest,
    request: Request,
    response: Response,
    db_session: Annotated[AsyncSession, Depends(get_db_session)],
) -> MfaEnrolmentCompleteResponse:
    await _limit_token("mfa_enrolment", payload.challenge_token)
    try:
        ctx = await mfa_challenge.load_challenge(
            db_session,
            raw_token=payload.challenge_token,
            purpose=OneTimeTokenPurpose.mfa_enrolment,
        )
        await _limit("mfa_enrolment_user", str(ctx.user.id))
        body, codes = await mfa_challenge.complete_login_enrolment(
            db_session,
            request=request,
            response=response,
            ctx=ctx,
            raw_token=payload.challenge_token,
            code=payload.code,
        )
    except MfaError as exc:
        _raise(exc)
    return MfaEnrolmentCompleteResponse.model_validate({**body, "recovery_codes": codes})


# ── Signed-in routes ─────────────────────────────────────────────────────────


@router.get("/status", response_model=MfaStatusResponse)
async def mfa_status(
    principal: Annotated[AuthenticatedPrincipal, Depends(get_current_principal)],
    db_session: Annotated[AsyncSession, Depends(get_db_session)],
) -> MfaStatusResponse:
    mode = settings.auth_step_up_mode
    if is_exempt(principal):
        return MfaStatusResponse(
            enabled=False,
            enrolled=False,
            pending_enrolment=False,
            step_up_mode=mode,
            step_up_required=False,
        )
    state = await _mfa.status(db_session, UUID(principal.user_id))
    org_id = _org_uuid(principal)
    policy = await load_policy(db_session, org_id) if org_id is not None else None
    in_grace = policy is not None and (
        policy.enforcement(datetime.now(UTC)) is MfaEnforcement.grace
    )
    return MfaStatusResponse(
        enabled=settings.auth_mfa_enabled,
        enrolled=state.enrolled,
        pending_enrolment=state.pending,
        factor_type="totp" if state.enrolled else None,
        confirmed_at=state.confirmed_at,
        last_used_at=state.last_used_at,
        recovery_codes_remaining=state.recovery_codes_remaining,
        organization_mfa_required=bool(policy and policy.mfa_required),
        enrolment_due_at=policy.enrolment_due_at() if policy is not None and in_grace else None,
        step_up_mode=mode,
        step_up_required=mode != "off" and (state.enrolled or mode == "required"),
    )


@router.post(
    "/totp/enroll",
    response_model=MfaEnrollResponse,
    responses=_RESPONSES,
    dependencies=[Depends(require_identity_authority)],
)
async def enroll_totp(
    payload: MfaEnrollRequest,
    request: Request,
    principal: Annotated[AuthenticatedPrincipal, Depends(get_current_principal)],
    db_session: Annotated[AsyncSession, Depends(get_db_session)],
) -> MfaEnrollResponse:
    user = await _app_user(db_session, principal)
    await _limit("mfa_enroll", str(user.id))
    try:
        started = await _mfa.start_enrolment(
            db_session, user=user, password=payload.password, password_hasher=_password_hasher
        )
    except MfaError as exc:
        _raise(exc)
    await _audit(db_session, principal, request, "auth.mfa.enrolment_started")
    await db_session.commit()
    return MfaEnrollResponse(
        secret=started.secret, otpauth_uri=started.otpauth_uri, expires_in=started.expires_in
    )


@router.post(
    "/totp/confirm",
    response_model=MfaRecoveryCodesResponse,
    responses=_RESPONSES,
    dependencies=[Depends(require_identity_authority)],
)
async def confirm_totp(
    payload: MfaConfirmRequest,
    request: Request,
    principal: Annotated[AuthenticatedPrincipal, Depends(get_current_principal)],
    db_session: Annotated[AsyncSession, Depends(get_db_session)],
) -> MfaRecoveryCodesResponse:
    user = await _app_user(db_session, principal)
    await _limit("mfa_enroll", str(user.id))
    now = datetime.now(UTC)
    try:
        codes = await _mfa.confirm_enrolment(db_session, user=user, code=payload.code, now=now)
    except MfaError as exc:
        _raise(exc)
    current = UUID(principal.auth_session_id) if principal.auth_session_id else None
    if current is not None:
        await _sessions.mark_session_mfa_verified(db_session, session_id=current, verified_at=now)
    revoked = await _sessions.mark_user_sessions_revoked_except(
        db_session, user_id=user.id, keep_session_id=current, revoked_at=now, reason="mfa_enrolled"
    )
    await _audit(
        db_session, principal, request, "auth.mfa.enrolled", extra={"sessions_revoked": revoked}
    )
    await _commit_and_tell(db_session, principal, "mfa_enabled")
    return MfaRecoveryCodesResponse(recovery_codes=codes)


@router.post("/step-up", response_model=MfaStepUpResponse, responses=_RESPONSES)
async def step_up(
    payload: MfaStepUpRequest,
    request: Request,
    principal: Annotated[AuthenticatedPrincipal, Depends(get_current_principal)],
    db_session: Annotated[AsyncSession, Depends(get_db_session)],
) -> MfaStepUpResponse:
    user = await _app_user(db_session, principal)
    await _limit("mfa_step_up", str(user.id))
    # Wrong step-up codes count towards the login lockout; a locked account cannot keep trying.
    if lockout.is_account_locked(user):
        _raise(MfaError("account_locked", "Account is temporarily locked", status_code=423))
    if not await _mfa.has_active_factor(db_session, user.id) or not principal.auth_session_id:
        _raise(
            MfaError(
                "step_up_requires_mfa",
                "Set up multi-factor authentication first.",
                status_code=status.HTTP_403_FORBIDDEN,
            )
        )
    try:
        result = await _mfa.verify_second_factor(
            db_session,
            user=user,
            code=payload.code,
            recovery_code=payload.recovery_code,
            now=datetime.now(UTC),
        )
    except MfaError as exc:
        await _audit(db_session, principal, request, "auth.step_up.failed", result="failure")
        await db_session.commit()
        _raise(exc)
    token = await one_time_tokens.issue(
        db_session,
        purpose=OneTimeTokenPurpose.step_up,
        user_id=user.id,
        organization_id=_org_uuid(principal),
        session_id=UUID(principal.auth_session_id),
        ttl_seconds=settings.auth_step_up_ttl_seconds,
    )
    await _audit(
        db_session, principal, request, "auth.step_up.succeeded", extra={"method": result.method}
    )
    record_mfa_event("step_up")
    await db_session.commit()
    return MfaStepUpResponse(step_up_token=token, expires_in=settings.auth_step_up_ttl_seconds)


@router.post(
    "/recovery-codes/regenerate",
    response_model=MfaRecoveryCodesResponse,
    responses=_RESPONSES,
    dependencies=[
        Depends(require_identity_authority),
        Depends(require_step_up("mfa.recovery_codes.regenerate")),
    ],
)
async def regenerate_recovery_codes(
    request: Request,
    principal: Annotated[AuthenticatedPrincipal, Depends(get_current_principal)],
    db_session: Annotated[AsyncSession, Depends(get_db_session)],
) -> MfaRecoveryCodesResponse:
    user = await _app_user(db_session, principal)
    try:
        codes = await _mfa.regenerate_codes(db_session, user_id=user.id)
    except MfaError as exc:
        _raise(exc)
    await _audit(db_session, principal, request, "auth.mfa.recovery_codes_regenerated")
    await _commit_and_tell(db_session, principal, "recovery_codes_regenerated")
    return MfaRecoveryCodesResponse(recovery_codes=codes)


@router.delete(
    "/totp",
    response_model=MfaDisableResponse,
    responses=_RESPONSES,
    dependencies=[Depends(require_identity_authority), Depends(require_step_up("mfa.disable"))],
)
async def disable_totp(
    request: Request,
    principal: Annotated[AuthenticatedPrincipal, Depends(get_current_principal)],
    db_session: Annotated[AsyncSession, Depends(get_db_session)],
) -> MfaDisableResponse:
    user = await _app_user(db_session, principal)
    org_ids = [membership.organization_id for membership in user.memberships]
    if any(policy.mfa_required for policy in await load_policies(db_session, org_ids)):
        _raise(
            MfaError(
                "mfa_required_by_policy",
                "Your organization requires multi-factor authentication.",
                status_code=status.HTTP_409_CONFLICT,
            )
        )
    removed = await _mfa.disable(db_session, user_id=user.id)
    await _audit(db_session, principal, request, "auth.mfa.disabled")
    await _commit_and_tell(db_session, principal, "mfa_disabled" if removed else None)
    return MfaDisableResponse(disabled=removed > 0)
