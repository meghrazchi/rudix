"""Open an app-auth session: tokens, refresh cookie, session row, audit (R09-02).

Extracted from ``POST /auth/login`` so password login, MFA verification, enrolment at login,
and the SSO callback open sessions the same way. ``auth_method`` and ``mfa_verified_at`` are
stored on the session row; the principal check and refresh read them. The caller commits.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Literal
from uuid import UUID, uuid4

from fastapi import Request, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.session_repository import AuthSessionRepository
from app.auth.token_codec import (
    create_app_access_token,
    create_app_refresh_token,
    decode_app_refresh_token,
)
from app.core.config import settings
from app.interfaces.http.auth_common import (
    _ip_address_from_request,
    _record_auth_audit,
    _trim_to_none,
)
from app.interfaces.http.auth_cookies import clear_session_hint_cookie, set_session_hint_cookie
from app.models.organization_member import OrganizationMember
from app.models.user import User

REFRESH_COOKIE_NAME = "rudix_refresh_token"
AuthMethod = Literal["password", "sso"]

_session_repository = AuthSessionRepository()


@dataclass(frozen=True)
class IssuedSession:
    session_id: UUID
    access_token: str
    refresh_token: str


def hash_refresh_token(refresh_token: str) -> str:
    return hashlib.sha256(refresh_token.encode("utf-8")).hexdigest()


def set_refresh_cookie(response: Response, refresh_token: str) -> None:
    response.set_cookie(
        key=REFRESH_COOKIE_NAME,
        value=refresh_token,
        httponly=True,
        secure=bool(settings.app_auth_cookie_secure),
        samesite=settings.app_auth_cookie_same_site,  # type: ignore[arg-type]
        max_age=settings.app_auth_refresh_token_ttl_seconds,
        path=settings.app_auth_cookie_path,
        domain=settings.app_auth_cookie_domain,
    )
    set_session_hint_cookie(response)


def clear_refresh_cookie(response: Response) -> None:
    response.delete_cookie(
        key=REFRESH_COOKIE_NAME,
        path=settings.app_auth_cookie_path,
        secure=bool(settings.app_auth_cookie_secure),
        httponly=True,
        samesite=settings.app_auth_cookie_same_site,  # type: ignore[arg-type]
        domain=settings.app_auth_cookie_domain,
    )
    clear_session_hint_cookie(response)


async def issue_session(
    db_session: AsyncSession,
    *,
    request: Request,
    response: Response,
    user: User,
    membership: OrganizationMember,
    auth_method: AuthMethod = "password",
    mfa_verified_at: datetime | None = None,
    sso_organization_id: UUID | None = None,
    audit_action: str = "auth.login.succeeded",
    audit_metadata: dict[str, object] | None = None,
) -> IssuedSession:
    """Create the token pair and session row, set the cookie, and record the audit row.

    ``sso_organization_id`` (1.0.0, B1) is the organisation of the SSO configuration that
    opened an SSO session; it is required when ``auth_method`` is ``sso`` and refused otherwise.
    """
    if (auth_method == "sso") != (sso_organization_id is not None):
        raise ValueError("sso_organization_id is set exactly for SSO sessions")
    session_id = uuid4()
    subject = str(user.id)
    org_id = str(membership.organization_id)
    refresh_token = create_app_refresh_token(
        subject=subject,
        session_id=str(session_id),
        role=membership.role,
        organization_id=org_id,
        email=user.email,
    )
    access_token = create_app_access_token(
        subject=subject,
        session_id=str(session_id),
        role=membership.role,
        organization_id=org_id,
        email=user.email,
    )
    set_refresh_cookie(response, refresh_token)
    refresh_jti = str(decode_app_refresh_token(refresh_token)["jti"])
    await _session_repository.create_session(
        db_session,
        organization_id=membership.organization_id,
        user_id=user.id,
        session_id=session_id,
        refresh_token_hash=hash_refresh_token(refresh_token),
        refresh_token_jti=refresh_jti,
        device_name=None,
        user_agent=_trim_to_none(request.headers.get("user-agent")),
        ip_address=_ip_address_from_request(request),
        expires_at=datetime.now(UTC)
        + timedelta(seconds=settings.app_auth_refresh_token_ttl_seconds),
        auth_method=auth_method,
        mfa_verified_at=mfa_verified_at,
        sso_organization_id=sso_organization_id,
    )
    metadata: dict[str, object] = {
        "status_code": status.HTTP_200_OK,
        "result": "success",
        "severity": "info",
        "email": user.email,
        "role": membership.role,
        "session_id": str(session_id),
        "auth_method": auth_method,
        "mfa": mfa_verified_at is not None,
    }
    metadata.update(audit_metadata or {})
    await _record_auth_audit(
        db_session,
        organization_id=membership.organization_id,
        user_id=user.id,
        action=audit_action,
        request=request,
        metadata=metadata,
    )
    return IssuedSession(
        session_id=session_id, access_token=access_token, refresh_token=refresh_token
    )
