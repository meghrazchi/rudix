"""Step-up dependency for sensitive actions (0.9.0, R09-02).

``require_step_up(action)`` consumes a single-use token from ``POST /auth/mfa/step-up``, sent
as ``X-Rudix-Step-Up`` and bound to the same user and session. ``AUTH_STEP_UP_MODE``:

- ``off``: no step-up.
- ``mfa_enrolled`` (default): users with an active factor must step up; users without one
  keep today's behaviour.
- ``required``: every user must step up; users without a factor get 403
  ``step_up_requires_mfa``.

API keys and service accounts never step up (they are not interactive), nor do principals of
the external JWKS providers (Clerk, Supabase), whose second factor lives with the provider.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from datetime import UTC, timedelta
from typing import Annotated, Any
from uuid import UUID

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import get_current_principal
from app.auth.models import AuthenticatedPrincipal
from app.core.config import settings
from app.core.logging import get_logger
from app.core.metrics_auth import record_mfa_event
from app.core.step_up_context import clear_step_up, mark_step_up
from app.db.session import get_db_session
from app.domains.auth.schemas.one_time_tokens import OneTimeTokenPurpose
from app.domains.auth.services import one_time_tokens
from app.domains.auth.services.mfa_service import MfaService
from app.interfaces.http.auth_common import _record_auth_audit
from app.models.auth_one_time_token import AuthOneTimeToken

STEP_UP_HEADER = "X-Rudix-Step-Up"
_EXEMPT_PROVIDERS = frozenset({"api_key", "service_account"})

_logger = get_logger("events.auth.step_up")
_mfa_service = MfaService()


def step_up_error(code: str, message: str, *, action: str) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail={"code": code, "message": message, "action": action},
    )


def _organization_uuid(principal: AuthenticatedPrincipal) -> UUID | None:
    try:
        return UUID(principal.organization_id) if principal.organization_id else None
    except ValueError:
        return None


def _session_uuid(principal: AuthenticatedPrincipal) -> UUID | None:
    try:
        return UUID(principal.auth_session_id) if principal.auth_session_id else None
    except ValueError:
        return None


def is_exempt(principal: AuthenticatedPrincipal) -> bool:
    if principal.api_key_id is not None or principal.auth_provider in _EXEMPT_PROVIDERS:
        return True
    return principal.auth_provider != "app"


async def _audit_failure(
    db_session: AsyncSession,
    *,
    principal: AuthenticatedPrincipal,
    request: Request,
    action: str,
    reason: str,
) -> None:
    record_mfa_event("step_up", "failure")
    _logger.info(
        "auth.step_up.rejected",
        action=action,
        reason=reason,
        user_id=principal.user_id,
        organization_id=principal.organization_id,
    )
    await _record_auth_audit(
        db_session,
        organization_id=_organization_uuid(principal),
        user_id=UUID(principal.user_id),
        action="auth.step_up.failed",
        request=request,
        metadata={
            "status_code": status.HTTP_403_FORBIDDEN,
            "result": "failure",
            "severity": "warning",
            "reason": reason,
            "step_up_action": action,
        },
    )
    await db_session.commit()


def _too_old(token: AuthOneTimeToken, max_age_seconds: int | None) -> bool:
    if max_age_seconds is None:
        return False
    issued = token.created_at
    if issued.tzinfo is None:
        issued = issued.replace(tzinfo=UTC)
    return one_time_tokens.clock() - issued > timedelta(seconds=max_age_seconds)


async def check_step_up(
    db_session: AsyncSession,
    *,
    request: Request,
    principal: AuthenticatedPrincipal,
    action: str,
    max_age_seconds: int | None = None,
) -> bool:
    """Raise 403 unless the request may run ``action``; True when a token was consumed.

    ``max_age_seconds`` (R11-09) also refuses a token issued longer ago than that, whatever
    ``AUTH_STEP_UP_TTL_SECONDS`` allows; the stale token is consumed all the same.
    """
    if is_exempt(principal) or settings.auth_step_up_mode == "off":
        return False
    user_id = UUID(principal.user_id)
    if not await _mfa_service.has_active_factor(db_session, user_id):
        if settings.auth_step_up_mode == "mfa_enrolled":
            return False
        await _audit_failure(
            db_session, principal=principal, request=request, action=action, reason="no_factor"
        )
        raise step_up_error(
            "step_up_requires_mfa",
            "Set up multi-factor authentication to perform this action.",
            action=action,
        )
    raw_token = (request.headers.get(STEP_UP_HEADER) or "").strip()
    session_id = _session_uuid(principal)
    token = None
    if raw_token and session_id is not None:
        token = await one_time_tokens.consume(
            db_session,
            purpose=OneTimeTokenPurpose.step_up,
            raw_token=raw_token,
            user_id=user_id,
            session_id=session_id,
        )
    if token is None or _too_old(token, max_age_seconds):
        reason = "missing_token" if not raw_token else "invalid_token"
        await _audit_failure(
            db_session, principal=principal, request=request, action=action, reason=reason
        )
        raise step_up_error(
            "step_up_required",
            "Confirm it is you with your second factor to continue.",
            action=action,
        )
    _logger.info("auth.step_up.consumed", action=action, user_id=principal.user_id)
    return True


def require_step_up(action: str) -> Callable[..., Any]:
    """FastAPI dependency factory: ``dependencies=[Depends(require_step_up("..."))]``."""

    async def dependency(
        request: Request,
        principal: Annotated[AuthenticatedPrincipal, Depends(get_current_principal)],
        db_session: Annotated[AsyncSession, Depends(get_db_session)],
    ) -> AsyncIterator[None]:
        consumed = await check_step_up(
            db_session, request=request, principal=principal, action=action
        )
        if not consumed:
            yield
            return
        marker = mark_step_up(action)
        try:
            yield
        finally:
            clear_step_up(marker)

    return dependency
