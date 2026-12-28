"""``POST /auth/reauthenticate``: password check for sensitive actions (1.1.0, R11-09).

Returns a single-use token, bound to the caller's user and session, for routes guarded by
``require_recent_auth`` (sent as ``X-Rudix-Reauth``). Users whom the MFA step-up applies to
use ``POST /auth/mfa/step-up`` instead. A wrong password counts towards the login lockout.
Passwords and tokens are never logged or written to audit metadata.
"""

from __future__ import annotations

from typing import Annotated, NoReturn
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import get_current_principal
from app.auth.models import AuthenticatedPrincipal
from app.auth.passwords import verify_password
from app.auth.repository import AuthRepository
from app.auth.step_up import is_exempt
from app.core.config import settings
from app.db.session import get_db_session
from app.domains.auth.schemas.one_time_tokens import OneTimeTokenPurpose
from app.domains.auth.schemas.reauth import ReauthErrorResponse, ReauthRequest, ReauthResponse
from app.domains.auth.services import lockout, one_time_tokens
from app.domains.email.account.queue import queue_account_locked
from app.interfaces.http.auth_common import (
    _enforce_auth_rate_limit,
    _password_hasher,
    _record_auth_audit,
)

router = APIRouter(prefix="/auth", tags=["auth"])

_RESPONSES: dict[int | str, dict[str, object]] = {
    status.HTTP_401_UNAUTHORIZED: {"model": ReauthErrorResponse},
    status.HTTP_409_CONFLICT: {"model": ReauthErrorResponse},
    status.HTTP_423_LOCKED: {"model": ReauthErrorResponse},
}
_users = AuthRepository()


def _refuse(status_code: int, code: str, message: str) -> NoReturn:
    raise HTTPException(status_code=status_code, detail={"code": code, "message": message})


def _org_uuid(principal: AuthenticatedPrincipal) -> UUID | None:
    try:
        return UUID(principal.organization_id) if principal.organization_id else None
    except ValueError:
        return None


async def _audit(
    db_session: AsyncSession,
    principal: AuthenticatedPrincipal,
    request: Request,
    *,
    succeeded: bool,
    reason: str | None = None,
) -> None:
    metadata: dict[str, object] = {
        "status_code": 200 if succeeded else 401,
        "result": "success" if succeeded else "failure",
        "severity": "info" if succeeded else "warning",
        "method": "password",
    }
    if reason is not None:
        metadata["reason"] = reason
    await _record_auth_audit(
        db_session,
        organization_id=_org_uuid(principal),
        user_id=UUID(principal.user_id),
        action="auth.reauth.succeeded" if succeeded else "auth.reauth.failed",
        request=request,
        metadata=metadata,
    )


@router.post("/reauthenticate", response_model=ReauthResponse, responses=_RESPONSES)
async def reauthenticate(
    payload: ReauthRequest,
    request: Request,
    principal: Annotated[AuthenticatedPrincipal, Depends(get_current_principal)],
    db_session: Annotated[AsyncSession, Depends(get_db_session)],
) -> ReauthResponse:
    if is_exempt(principal) or not principal.auth_session_id:
        _refuse(
            status.HTTP_409_CONFLICT,
            "reauth_unavailable",
            "Re-authentication is managed outside Rudix for this account.",
        )
    user = await _users.get_user_by_id(db_session, user_id=UUID(principal.user_id))
    if user is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Unknown principal")
    await _enforce_auth_rate_limit(
        action="reauth",
        key_parts=[str(user.id)],
        limit=settings.rate_limit_auth_login_requests,
        window_seconds=settings.rate_limit_window_seconds,
    )
    if lockout.is_account_locked(user):
        _refuse(status.HTTP_423_LOCKED, "account_locked", "Account is temporarily locked")
    if not user.hashed_password or user.password_state == "unset":
        _refuse(
            status.HTTP_409_CONFLICT,
            "reauth_unavailable",
            "This account has no password. Set up multi-factor authentication instead.",
        )
    if not verify_password(
        payload.password.get_secret_value(), user.hashed_password, _password_hasher
    ):
        if lockout.register_failed_attempt(user):
            await queue_account_locked(db_session, user)
        await _audit(db_session, principal, request, succeeded=False, reason="invalid_password")
        await db_session.commit()
        _refuse(status.HTTP_401_UNAUTHORIZED, "invalid_password", "The password is not correct.")
    token = await one_time_tokens.issue(
        db_session,
        purpose=OneTimeTokenPurpose.reauth,
        user_id=user.id,
        organization_id=_org_uuid(principal),
        session_id=UUID(principal.auth_session_id),
        ttl_seconds=settings.auth_reauth_ttl_seconds,
    )
    await _audit(db_session, principal, request, succeeded=True)
    await db_session.commit()
    return ReauthResponse(reauth_token=token, expires_in=settings.auth_reauth_ttl_seconds)
