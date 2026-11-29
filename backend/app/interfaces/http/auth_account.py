"""Account verification and password reset routes (0.9.0, A1, R09-01).

No self-serve signup: accounts come from invitations, SCIM, and SSO. ``forgot-password`` and
``resend-verification`` answer ``202 {"accepted": true}`` for every address (known, unknown,
inactive, SSO-only) and only rate-limit and enqueue; the worker decides whether to send.
Rate-limit keys use the SHA-256 of the address, never the address itself.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.logging import get_logger
from app.core.metrics_auth import AccountEvent, record_account_event
from app.db.session import get_db_session
from app.domains.auth.schemas.account import (
    AccountRequestAcceptedResponse,
    ForgotPasswordRequest,
    InvalidTokenErrorResponse,
    PasswordPolicyErrorResponse,
    ResendVerificationRequest,
    ResetPasswordRequest,
    ResetPasswordResponse,
    VerifyEmailRequest,
    VerifyEmailResponse,
)
from app.domains.auth.services import account_recovery_service as recovery
from app.domains.auth.services import password_policy
from app.interfaces.http.auth_common import (
    _enforce_auth_rate_limit,
    _ip_address_from_request,
    _normalize_email,
    _password_hasher,
    _record_auth_audit,
)

router = APIRouter(prefix="/auth", tags=["auth-account"])

SEND_PASSWORD_RESET_TASK = "auth.account.send_password_reset"
SEND_VERIFICATION_TASK = "auth.account.send_verification"

_logger = get_logger("events.auth.account")

_INVALID_TOKEN_DETAIL = {
    "code": "invalid_or_expired_token",
    "message": "This link is invalid or has expired.",
}
_RESPONSES_INVALID_TOKEN: dict[int | str, dict[str, Any]] = {
    status.HTTP_400_BAD_REQUEST: {"model": InvalidTokenErrorResponse}
}


def enqueue_account_task(task_name: str, kwargs: dict[str, str | None]) -> None:
    """Send the task by name (no import of the worker module on the request path)."""
    from app.workers.celery_app import celery_app

    celery_app.send_task(task_name, kwargs=kwargs)


async def _accept_mail_request(
    *, request: Request, email: str, action: str, task_name: str, event: AccountEvent
) -> AccountRequestAcceptedResponse:
    normalized = _normalize_email(email)
    hashed = recovery.email_hash(normalized)
    ip_address = _ip_address_from_request(request)
    window = settings.rate_limit_auth_recovery_window_seconds
    try:
        await _enforce_auth_rate_limit(
            action=f"{action}_ip",
            key_parts=[ip_address or "unknown"],
            limit=settings.rate_limit_auth_recovery_ip_requests,
            window_seconds=window,
        )
        await _enforce_auth_rate_limit(
            action=f"{action}_email",
            key_parts=[hashed],
            limit=settings.rate_limit_auth_recovery_email_requests,
            window_seconds=window,
        )
    except HTTPException as exc:
        if exc.status_code == status.HTTP_429_TOO_MANY_REQUESTS:
            record_account_event(event, "failure")
        raise
    try:
        enqueue_account_task(
            task_name, {"email_hash": hashed[:12], "email": normalized, "ip": ip_address}
        )
    except Exception as exc:  # the answer must not depend on the broker
        _logger.warning(
            "auth.account.enqueue_failed",
            task=task_name,
            email_hash=hashed[:12],
            error_type=type(exc).__name__,
        )
    record_account_event(event, "accepted")
    _logger.info("auth.account.requested", task=task_name, email_hash=hashed[:12])
    return AccountRequestAcceptedResponse()


@router.post(
    "/forgot-password",
    response_model=AccountRequestAcceptedResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
async def forgot_password(
    payload: ForgotPasswordRequest, request: Request
) -> AccountRequestAcceptedResponse:
    return await _accept_mail_request(
        request=request,
        email=payload.email,
        action="recovery_forgot",
        task_name=SEND_PASSWORD_RESET_TASK,
        event="reset_requested",
    )


@router.post(
    "/resend-verification",
    response_model=AccountRequestAcceptedResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
async def resend_verification(
    payload: ResendVerificationRequest, request: Request
) -> AccountRequestAcceptedResponse:
    return await _accept_mail_request(
        request=request,
        email=payload.email,
        action="recovery_verify",
        task_name=SEND_VERIFICATION_TASK,
        event="verification_requested",
    )


def _send_password_changed_email(change: recovery.AccountChange) -> None:
    if change.organization_id is None:
        return
    from app.workers.email_tasks import dispatch_email

    base_url = str(settings.frontend_base_url).rstrip("/")
    dispatch_email(
        organization_id=str(change.organization_id),
        user_id=str(change.user_id),
        recipient_email=change.email,
        event_type="security_alert",
        template_name="password_changed.html",
        subject="Your Rudix password was changed",
        template_context={
            "recipient_name": change.display_name,
            "occurred_at": datetime.now(UTC).strftime("%Y-%m-%d %H:%M"),
            "action_url": f"{base_url}/login",
        },
    )


@router.post(
    "/reset-password",
    response_model=ResetPasswordResponse,
    responses={
        **_RESPONSES_INVALID_TOKEN,
        # Explicit description: the default is the HTTPStatus phrase, which differs
        # between Python 3.12 ("Unprocessable Entity") and 3.13 ("Unprocessable Content").
        status.HTTP_422_UNPROCESSABLE_ENTITY: {
            "model": PasswordPolicyErrorResponse,
            "description": "Unprocessable Content",
        },
    },
)
async def reset_password(
    payload: ResetPasswordRequest,
    request: Request,
    db_session: Annotated[AsyncSession, Depends(get_db_session)],
) -> ResetPasswordResponse:
    try:
        change = await recovery.reset_password(
            db_session,
            raw_token=payload.token,
            new_password=payload.new_password,
            hasher=_password_hasher,
        )
    except recovery.InvalidOrExpiredToken:
        await db_session.rollback()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=dict(_INVALID_TOKEN_DETAIL)
        ) from None
    except recovery.PasswordPolicyFailed as exc:
        await db_session.rollback()
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={
                "code": "password_policy_failed",
                "message": "The new password does not meet the password policy.",
                "violations": list(exc.violations),
                "policy": password_policy.policy_summary(),
            },
        ) from None
    await _record_auth_audit(
        db_session,
        organization_id=change.organization_id,
        user_id=change.user_id,
        action="auth.password.reset.completed",
        request=request,
        metadata={
            "status_code": status.HTTP_200_OK,
            "result": "success",
            "severity": "warning",
            "sessions_revoked": True,
        },
    )
    await db_session.commit()
    _send_password_changed_email(change)
    return ResetPasswordResponse()


@router.post(
    "/verify-email",
    response_model=VerifyEmailResponse,
    responses=_RESPONSES_INVALID_TOKEN,
)
async def verify_email(
    payload: VerifyEmailRequest,
    request: Request,
    db_session: Annotated[AsyncSession, Depends(get_db_session)],
) -> VerifyEmailResponse:
    try:
        change = await recovery.verify_email(db_session, raw_token=payload.token)
    except recovery.InvalidOrExpiredToken:
        await db_session.rollback()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=dict(_INVALID_TOKEN_DETAIL)
        ) from None
    await _record_auth_audit(
        db_session,
        organization_id=change.organization_id,
        user_id=change.user_id,
        action="auth.email.verified",
        request=request,
        metadata={"status_code": status.HTTP_200_OK, "result": "success", "severity": "info"},
    )
    await db_session.commit()
    return VerifyEmailResponse()
