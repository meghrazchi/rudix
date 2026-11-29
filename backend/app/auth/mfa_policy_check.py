"""Principal check for the organisation MFA requirement (0.9.0, R09-02).

Once an organisation's grace period has ended, a member whose session is not MFA-verified
(and was not opened through that organisation's SSO, which defers to the identity provider;
1.0.0: an SSO session of another organisation does not count) may only reach the
MFA, session, and logout routes, in that organisation; every other request answers 403
``mfa_enrolment_required``. API keys and service accounts never reach this check (they do not
authenticate through the app provider). The policy is read from the per-organisation cache,
so a warm request adds no query.
"""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID

from fastapi import Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.errors import CodedAuthorizationError
from app.auth.principal_snapshot import SessionSnapshot
from app.core.config import settings
from app.core.logging import get_logger
from app.core.metrics_auth import record_mfa_event
from app.domains.auth.services.login_policy import MfaEnforcement, load_policy

MFA_ENROLMENT_REQUIRED = "mfa_enrolment_required"
_EXEMPT_PREFIXES = ("/auth/mfa/",)
_EXEMPT_PATHS = frozenset({"/auth/session", "/auth/logout", "/auth/logout-all"})

_logger = get_logger("events.auth.mfa")


def _route_path(request: Request) -> str:
    path = str(request.scope.get("path") or "")
    prefix = settings.api_prefix.rstrip("/")
    if prefix and path.startswith(prefix):
        path = path[len(prefix) :]
    return path.rstrip("/") or "/"


def is_exempt_path(request: Request) -> bool:
    path = _route_path(request)
    if path in _EXEMPT_PATHS:
        return True
    return any(path.startswith(prefix) or path + "/" == prefix for prefix in _EXEMPT_PREFIXES)


def sso_exempts(
    auth_method: str | None,
    sso_organization_id: UUID | None,
    organization_id: UUID | str,
    *,
    session_organization_id: UUID | None = None,
) -> bool:
    """An SSO session defers MFA to the IdP only in the SSO organisation (1.0.0, B1).

    A session row without ``sso_organization_id`` (written by a 0.9.0 process during a rolling
    deploy, after the migration's data step) falls back to the session's own organisation: the
    SSO callback opens the session in the configuration's organisation and refresh never
    changes it, so for an SSO row that is the SSO organisation.
    """
    if auth_method != "sso":
        return False
    sso_org = sso_organization_id if sso_organization_id is not None else session_organization_id
    return sso_org is not None and str(sso_org) == str(organization_id)


def session_satisfies_mfa(session: SessionSnapshot, organization_id: UUID | str) -> bool:
    if session.mfa_verified_at is not None:
        return True
    return sso_exempts(
        session.auth_method,
        session.sso_organization_id,
        organization_id,
        session_organization_id=session.organization_id,
    )


async def enforce_org_mfa_policy(
    db_session: AsyncSession,
    *,
    request: Request,
    session: SessionSnapshot,
    organization_id: str,
    user_id: UUID,
) -> None:
    if not settings.auth_mfa_enabled or session_satisfies_mfa(session, organization_id):
        return
    if is_exempt_path(request):
        return
    try:
        org_uuid = UUID(organization_id)
    except ValueError:
        return
    policy = await load_policy(db_session, org_uuid)
    if policy.enforcement(datetime.now(UTC)) is not MfaEnforcement.enforced:
        return
    record_mfa_event("policy_blocked", "blocked")
    _logger.info(
        "auth.mfa.policy_blocked",
        organization_id=organization_id,
        user_id=str(user_id),
        surface="request",
    )
    raise CodedAuthorizationError(
        MFA_ENROLMENT_REQUIRED,
        "This organization requires multi-factor authentication. Set it up to continue.",
    )
