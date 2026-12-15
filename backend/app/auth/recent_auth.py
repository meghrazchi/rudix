"""Fresh re-authentication for the most sensitive owner actions (1.1.0, R11-09).

``require_recent_auth(action)`` guards setting, rotating, and removing an organization model
key. The caller proves it is still the account holder, within the last ten minutes:

- with the MFA step-up (``X-Rudix-Step-Up``, ``POST /auth/mfa/step-up``) whenever the step-up
  rules apply to the user (a factor is enrolled and ``AUTH_STEP_UP_MODE`` is not ``off``, or
  the mode is ``required``);
- otherwise with a password check: ``POST /auth/reauthenticate`` returns a single-use token,
  bound to the user and the session, sent as ``X-Rudix-Reauth`` and valid for
  ``AUTH_REAUTH_TTL_SECONDS`` (at most ten minutes).

API keys and service accounts are refused before this runs (owner-only routes); principals of
the external JWKS providers (Clerk, Supabase) keep their provider's re-authentication, as for
the step-up.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from typing import Annotated, Any
from uuid import UUID

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import get_current_principal
from app.auth.models import AuthenticatedPrincipal
from app.auth.step_up import check_step_up, is_exempt
from app.core.config import settings
from app.core.logging import get_logger
from app.core.step_up_context import clear_step_up, mark_step_up
from app.db.session import get_db_session
from app.domains.auth.schemas.one_time_tokens import OneTimeTokenPurpose
from app.domains.auth.services import one_time_tokens
from app.domains.auth.services.mfa_service import MfaService
from app.interfaces.http.auth_common import _record_auth_audit

REAUTH_HEADER = "X-Rudix-Reauth"
# "Within the last ten minutes": also caps step-up tokens (AUTH_STEP_UP_TTL_SECONDS <= 900).
RECENT_AUTH_MAX_AGE_SECONDS = 600

_logger = get_logger("events.auth.reauth")
_mfa_service = MfaService()


def reauth_error(action: str) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail={
            "code": "reauth_required",
            "message": "Confirm your password to continue.",
            "action": action,
        },
    )


def _uuid(value: str | None) -> UUID | None:
    try:
        return UUID(value) if value else None
    except ValueError:
        return None


async def step_up_applies(db_session: AsyncSession, user_id: UUID) -> bool:
    """Whether the user re-authenticates with the MFA step-up rather than a password."""
    mode = settings.auth_step_up_mode
    if mode == "off":
        return False
    if mode == "required":
        return True
    return await _mfa_service.has_active_factor(db_session, user_id)


async def _consume_reauth(
    db_session: AsyncSession,
    *,
    request: Request,
    principal: AuthenticatedPrincipal,
    action: str,
) -> None:
    user_id = UUID(principal.user_id)
    raw_token = (request.headers.get(REAUTH_HEADER) or "").strip()
    session_id = _uuid(principal.auth_session_id)
    token = None
    if raw_token and session_id is not None:
        token = await one_time_tokens.consume(
            db_session,
            purpose=OneTimeTokenPurpose.reauth,
            raw_token=raw_token,
            user_id=user_id,
            session_id=session_id,
        )
    if token is not None:
        _logger.info("auth.reauth.consumed", action=action, user_id=principal.user_id)
        return
    reason = "missing_token" if not raw_token else "invalid_token"
    _logger.info(
        "auth.reauth.rejected",
        action=action,
        reason=reason,
        user_id=principal.user_id,
        organization_id=principal.organization_id,
    )
    await _record_auth_audit(
        db_session,
        organization_id=_uuid(principal.organization_id),
        user_id=user_id,
        action="auth.reauth.failed",
        request=request,
        metadata={
            "status_code": status.HTTP_403_FORBIDDEN,
            "result": "failure",
            "severity": "warning",
            "reason": reason,
            "reauth_action": action,
        },
    )
    await db_session.commit()
    raise reauth_error(action)


async def verify_recent_auth(
    request: Request,
    principal: AuthenticatedPrincipal,
    db_session: AsyncSession,
    action: str,
) -> None:
    """Check (and consume) the fresh re-authentication for ``action``; commits the use.

    For handlers that need the check only on some request shapes; ``require_recent_auth``
    is the dependency form.
    """
    if is_exempt(principal):
        return
    if await step_up_applies(db_session, UUID(principal.user_id)):
        await check_step_up(
            db_session,
            request=request,
            principal=principal,
            action=action,
            max_age_seconds=RECENT_AUTH_MAX_AGE_SECONDS,
        )
    else:
        await _consume_reauth(db_session, request=request, principal=principal, action=action)
    # Commit the consumption now: a refused action rolls its own changes back, and the
    # token must stay used either way (single use).
    await db_session.commit()


def require_recent_auth(action: str) -> Callable[..., Any]:
    """FastAPI dependency factory for a fresh re-authentication before ``action``.

    Declare it as a route parameter after the authorization and rate-limit dependencies
    (``_: Annotated[None, Depends(require_recent_auth("..."))]``), not in
    ``dependencies=[...]``: route-level dependencies run first, so a caller refused by the
    owner check or the rate limit would still use up the single-use token.
    """

    async def dependency(
        request: Request,
        principal: Annotated[AuthenticatedPrincipal, Depends(get_current_principal)],
        db_session: Annotated[AsyncSession, Depends(get_db_session)],
    ) -> AsyncIterator[None]:
        if is_exempt(principal):
            yield
            return
        await verify_recent_auth(request, principal, db_session, action)
        marker = mark_step_up(action)
        try:
            yield
        finally:
            clear_step_up(marker)

    return dependency
