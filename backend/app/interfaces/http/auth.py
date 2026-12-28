from __future__ import annotations

from datetime import UTC, datetime, timedelta
from time import time
from typing import Annotated, NoReturn
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import get_current_principal
from app.auth.errors import AuthenticationError
from app.auth.models import AuthenticatedPrincipal
from app.auth.passwords import (
    hash_password,
    verify_password,
)
from app.auth.permission_service import PermissionService
from app.auth.repository import AuthRepository
from app.auth.session_repository import AuthSessionRepository
from app.auth.token_codec import (
    create_app_access_token,
    create_app_refresh_token,
    decode_app_access_token,
    decode_app_refresh_token,
)
from app.core.config import AuthProvider, settings
from app.db.session import get_db_session
from app.domains.auth.schemas.auth import (
    AuthActiveSessionListResponse,
    AuthActiveSessionResponse,
    AuthCurrentSessionResponse,
    AuthEffectivePermissionsResponse,
    AuthLoginRequest,
    AuthLoginResponse,
    AuthLogoutRequest,
    AuthLogoutResponse,
    AuthMfaChallengeResponse,
    AuthRefreshRequest,
    AuthRefreshResponse,
    AuthSessionResponse,
)
from app.domains.auth.services import mfa_login
from app.domains.auth.services.session_issuer import (
    REFRESH_COOKIE_NAME,
    clear_refresh_cookie,
    hash_refresh_token,
    issue_session,
    set_refresh_cookie,
)
from app.domains.email.account.queue import queue_account_locked
from app.domains.portability.services import org_lifecycle
from app.interfaces.http.auth_common import (
    _DUMMY_PASSWORD_HASH,
    _enforce_auth_rate_limit,
    _ip_address_from_request,
    _normalize_email,
    _password_hasher,
    _record_auth_audit,
    _reject_unverified_login,
    _trim_to_none,
)
from app.interfaces.http.auth_cookies import (
    enforce_cookie_request_origin,
    with_session_hint_cleared,
)
from app.models.auth_session import AuthRefreshSession
from app.models.enums import OrganizationRole
from app.models.organization import Organization
from app.models.organization_member import OrganizationMember
from app.models.user import User

router = APIRouter(prefix="/auth", tags=["auth"])

_REFRESH_COOKIE_NAME = REFRESH_COOKIE_NAME
# Refresh failures that end the browser session: invalid, revoked, reused, cross-org.
_REFRESH_REJECTED_STATUS_CODES = frozenset(
    {status.HTTP_401_UNAUTHORIZED, status.HTTP_403_FORBIDDEN}
)
_repository = AuthRepository()
_session_repository = AuthSessionRepository()
_permission_service = PermissionService()


def _unauthorized(detail: str) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail=detail,
        headers={"WWW-Authenticate": "Bearer"},
    )


def _organization_uuid_from_claim(claims: dict[str, object]) -> UUID | None:
    org_claim = claims.get("org_id")
    if not isinstance(org_claim, str):
        return None
    try:
        return UUID(org_claim)
    except ValueError:
        return None


def _session_id_from_claims(claims: dict[str, object]) -> str | None:
    """Return the auth session id a token belongs to.

    App tokens carry the server-side session id in the ``session_id`` claim (the ``jti`` is
    a per-token identifier that changes on every rotation). Tokens without a usable
    ``session_id`` claim (legacy tokens) fall back to the ``jti``, the previous behaviour.
    """
    for claim in ("session_id", "jti"):
        value = claims.get(claim)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def _display_name_from_email(email: str) -> str:
    local_part = email.split("@")[0].strip()
    if not local_part:
        return "Rudix User"
    chunks = [chunk for chunk in local_part.replace("_", "-").split("-") if chunk]
    if not chunks:
        return "Rudix User"
    return " ".join(chunk[:1].upper() + chunk[1:] for chunk in chunks)


def _workspace_slug_from_email(email: str) -> str:
    local_part = email.split("@")[0].strip().lower()
    slug_base = "".join(ch if ch.isalnum() else "-" for ch in local_part)
    slug_base = "-".join(part for part in slug_base.split("-") if part)
    if not slug_base:
        slug_base = "workspace"
    return f"{slug_base}-{uuid4().hex[:8]}"


async def _resolve_user_from_subject(
    db_session: AsyncSession,
    *,
    subject: str,
) -> User | None:
    try:
        return await _repository.get_user_by_id(db_session, user_id=UUID(subject))
    except ValueError:
        return await _repository.get_user_by_external_auth_id(
            db_session,
            external_auth_id=subject,
        )


def _select_active_membership(
    user: User,
    *,
    organization_id: str | None,
) -> OrganizationMember:
    # 1.7.0 (R17-03): organizations that are importing or failed to import are never offered
    # at login or by the workspace switcher.
    memberships = org_lifecycle.selectable_memberships(user.memberships)
    if not memberships:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="No organization membership found for principal",
        )

    if organization_id is not None:
        for membership in memberships:
            if str(membership.organization_id) == organization_id:
                return membership
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Cross-organization access is not allowed",
        )

    for membership in memberships:
        if membership.organization_id == user.organization_id:
            return membership

    return memberships[0]


_set_refresh_cookie = set_refresh_cookie
_clear_refresh_cookie = clear_refresh_cookie
_hash_refresh_token = hash_refresh_token


def _now_utc() -> datetime:
    return datetime.now(UTC)


def _is_account_locked(user: User) -> bool:
    if user.account_locked_until is None:
        return False
    return user.account_locked_until > _now_utc()


def _increment_failed_login_attempts(user: User) -> None:
    user.failed_login_attempts += 1


def _reset_failed_login_state(user: User) -> None:
    user.failed_login_attempts = 0
    user.account_locked_at = None
    user.account_locked_until = None


def _lock_account(user: User) -> None:
    user.account_locked_at = _now_utc()
    user.account_locked_until = _now_utc() + timedelta(minutes=15)
    user.password_state = "locked"


def _build_session_response(
    *,
    user: User,
    membership: OrganizationMember,
    access_token: str,
    session_id: UUID,
) -> AuthSessionResponse:
    organization = membership.organization
    return AuthSessionResponse(
        access_token=access_token,
        expires_in=settings.app_auth_access_token_ttl_seconds,
        user_id=str(user.id),
        email=user.email,
        role=membership.role,
        organization_id=str(membership.organization_id),
        organization_name=organization.name if organization is not None else None,
        session_id=str(session_id),
    )


def _build_refresh_response(
    *,
    user: User,
    membership: OrganizationMember,
    access_token: str,
    session_id: UUID,
) -> AuthRefreshResponse:
    organization = membership.organization
    return AuthRefreshResponse(
        access_token=access_token,
        expires_in=settings.app_auth_access_token_ttl_seconds,
        user_id=str(user.id),
        email=user.email,
        role=membership.role,
        organization_id=str(membership.organization_id),
        organization_name=organization.name if organization is not None else None,
        session_id=str(session_id),
    )


def _session_claims_to_response(
    *,
    user: User,
    membership: OrganizationMember,
    session_id: UUID,
    access_token_expires_in: int,
) -> AuthCurrentSessionResponse:
    organization = membership.organization
    return AuthCurrentSessionResponse(
        session_id=str(session_id),
        user_id=str(user.id),
        email=user.email,
        role=membership.role,
        organization_id=str(membership.organization_id),
        organization_name=organization.name if organization is not None else None,
        access_token_expires_in=access_token_expires_in,
    )


def _extract_bearer_token_from_request(request: Request) -> str | None:
    authorization = _trim_to_none(request.headers.get("authorization"))
    if authorization is None:
        return None
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer":
        return None
    cleaned = _trim_to_none(token)
    return cleaned


async def _auto_provision_user(
    db_session: AsyncSession,
    *,
    email: str,
    password: str | None = None,
) -> User:
    display_name = _display_name_from_email(email)
    organization = Organization(
        name=f"{display_name} Workspace",
        slug=_workspace_slug_from_email(email),
    )
    db_session.add(organization)
    await db_session.flush()

    user = User(
        organization_id=organization.id,
        external_auth_id=str(uuid4()),
        email=email,
        display_name=display_name,
        hashed_password=hash_password(password, _password_hasher) if password else None,
        password_state="active" if password else "unset",
        password_changed_at=_now_utc() if password else None,
    )
    db_session.add(user)
    await db_session.flush()

    db_session.add(
        OrganizationMember(
            organization_id=organization.id,
            user_id=user.id,
            role=OrganizationRole.owner.value,
        )
    )
    await db_session.commit()

    hydrated_user = await _repository.get_user_by_id(db_session, user_id=user.id)
    if hydrated_user is None:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="User provisioning failed",
        )
    return hydrated_user


@router.post("/login", response_model=AuthLoginResponse)
async def login(
    payload: AuthLoginRequest,
    request: Request,
    response: Response,
    db_session: Annotated[AsyncSession, Depends(get_db_session)],
) -> AuthSessionResponse | AuthMfaChallengeResponse:
    if settings.auth_provider != AuthProvider.app:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Password login is unavailable for the selected auth provider",
        )

    email = _normalize_email(payload.email)
    await _enforce_auth_rate_limit(
        action="login",
        key_parts=[email, _ip_address_from_request(request) or "unknown"],
        limit=settings.rate_limit_auth_login_requests,
        window_seconds=settings.rate_limit_window_seconds,
    )
    user = await _repository.get_user_by_email(db_session, email=email)
    if user is None:
        if not settings.app_auth_auto_provision_users:
            verify_password(payload.password, _DUMMY_PASSWORD_HASH, _password_hasher)
            await _record_auth_audit(
                db_session,
                organization_id=None,
                user_id=None,
                action="auth.login.failed",
                request=request,
                metadata={
                    "status_code": status.HTTP_401_UNAUTHORIZED,
                    "result": "failure",
                    "severity": "warning",
                    "reason": "unknown_email",
                    "email": email,
                },
            )
            await db_session.commit()
            raise _unauthorized("Invalid email or password")
        user = await _auto_provision_user(db_session, email=email, password=payload.password)

    if _is_account_locked(user):
        await _record_auth_audit(
            db_session,
            organization_id=user.organization_id,
            user_id=user.id,
            action="auth.login.failed",
            request=request,
            metadata={
                "status_code": status.HTTP_423_LOCKED,
                "result": "failure",
                "severity": "warning",
                "reason": "account_locked",
                "email": user.email,
            },
        )
        await db_session.commit()
        raise HTTPException(
            status_code=status.HTTP_423_LOCKED,
            detail="Account is temporarily locked",
        )

    if user.hashed_password is None:
        verify_password(payload.password, _DUMMY_PASSWORD_HASH, _password_hasher)
        await _record_auth_audit(
            db_session,
            organization_id=user.organization_id,
            user_id=user.id,
            action="auth.login.failed",
            request=request,
            metadata={
                "status_code": status.HTTP_401_UNAUTHORIZED,
                "result": "failure",
                "severity": "warning",
                "reason": "password_not_configured",
                "email": user.email,
            },
        )
        await db_session.commit()
        raise _unauthorized("Invalid email or password")

    password_matches = verify_password(payload.password, user.hashed_password, _password_hasher)
    # A deactivated account is answered and counted like a wrong password; only the audit row
    # names the reason.
    if not password_matches or not user.is_active:
        failure_reason = "user_inactive" if password_matches else "invalid_password"
        _increment_failed_login_attempts(user)
        lock_reason = None
        if user.failed_login_attempts >= 5:
            _lock_account(user)
            lock_reason = "account_locked"
            await _record_auth_audit(
                db_session,
                organization_id=user.organization_id,
                user_id=user.id,
                action="auth.account.locked",
                request=request,
                metadata={
                    "status_code": status.HTTP_423_LOCKED,
                    "result": "failure",
                    "severity": "warning",
                    "reason": "too_many_failed_logins",
                    "email": user.email,
                },
            )
        await _record_auth_audit(
            db_session,
            organization_id=user.organization_id,
            user_id=user.id,
            action="auth.login.failed",
            request=request,
            metadata={
                "status_code": status.HTTP_401_UNAUTHORIZED,
                "result": "failure",
                "severity": "warning",
                "reason": lock_reason or failure_reason,
                "email": user.email,
            },
        )
        if lock_reason is not None:
            await queue_account_locked(db_session, user)
        await db_session.commit()
        raise _unauthorized("Invalid email or password")

    # 0.9.0 (R09-02): while a second factor is pending, the password alone must not clear
    # the failure count, or re-entering it would reset the MFA lockout. An expired lock
    # starts a fresh count.
    pending_failures = 0 if user.account_locked_until is not None else user.failed_login_attempts
    _reset_failed_login_state(user)
    user.password_state = "active"
    user.password_changed_at = user.password_changed_at or _now_utc()
    await _reject_unverified_login(db_session, user=user, request=request)

    membership = _select_active_membership(user, organization_id=None)
    # 0.9.0 (R09-02): a second factor, or enrolment when the organisation requires it.
    gate = await mfa_login.login_gate(db_session, user=user, membership=membership, request=request)
    if gate.challenge is not None:
        user.failed_login_attempts = pending_failures
        await db_session.commit()
        return gate.challenge
    issued = await issue_session(
        db_session, request=request, response=response, user=user, membership=membership
    )
    await db_session.commit()

    session_response = _build_session_response(
        user=user,
        membership=membership,
        access_token=issued.access_token,
        session_id=issued.session_id,
    )
    session_response.mfa_enrolment_due_at = gate.enrolment_due_at
    return session_response


async def _refuse_refresh_reuse(
    db_session: AsyncSession,
    request: Request,
    session_record: AuthRefreshSession,
    user: User,
) -> NoReturn:
    """Revoke every session of the user, audit the reuse, and answer 403."""
    await _session_repository.mark_user_sessions_revoked(
        db_session,
        user_id=user.id,
        revoked_at=_now_utc(),
        reason="refresh_token_reuse_detected",
    )
    await _record_auth_audit(
        db_session,
        organization_id=session_record.organization_id,
        user_id=user.id,
        action="auth.token.reuse_detected",
        request=request,
        metadata={
            "status_code": status.HTTP_403_FORBIDDEN,
            "result": "failure",
            "severity": "warning",
            "reason": "refresh_token_reuse_detected",
            "session_id": str(session_record.session_id),
        },
    )
    await db_session.commit()
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="Refresh token reuse detected",
    )


@router.post("/token/refresh", response_model=AuthRefreshResponse)
async def refresh_access_token(
    request: Request,
    response: Response,
    db_session: Annotated[AsyncSession, Depends(get_db_session)],
    payload: AuthRefreshRequest | None = None,
) -> AuthRefreshResponse:
    enforce_cookie_request_origin(request, endpoint="refresh")
    try:
        return await _refresh_access_token(request, response, db_session, payload)
    except HTTPException as exc:
        if exc.status_code in _REFRESH_REJECTED_STATUS_CODES:
            with_session_hint_cleared(exc)
        raise


async def _refresh_access_token(
    request: Request,
    response: Response,
    db_session: AsyncSession,
    payload: AuthRefreshRequest | None,
) -> AuthRefreshResponse:
    if settings.auth_provider != AuthProvider.app:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Refresh is unavailable for the selected auth provider",
        )

    raw_refresh_token = _trim_to_none(request.cookies.get(_REFRESH_COOKIE_NAME))
    if raw_refresh_token is None and payload is not None:
        raw_refresh_token = _trim_to_none(payload.refresh_token)
    if raw_refresh_token is None:
        raise _unauthorized("Missing refresh token")

    try:
        claims = decode_app_refresh_token(raw_refresh_token)
    except AuthenticationError as exc:
        raise _unauthorized(str(exc)) from exc

    audit_org_id = _organization_uuid_from_claim(claims)
    session_id = _session_id_from_claims(claims)
    await _enforce_auth_rate_limit(
        action="refresh",
        key_parts=[session_id or _hash_refresh_token(raw_refresh_token)],
        limit=settings.rate_limit_auth_refresh_requests,
        window_seconds=settings.rate_limit_window_seconds,
    )
    token_hash = _hash_refresh_token(raw_refresh_token)
    session_record = await _session_repository.get_session_by_token_hash(
        db_session, refresh_token_hash=token_hash
    )
    if session_record is None:
        await _record_auth_audit(
            db_session,
            organization_id=audit_org_id,
            user_id=None,
            action="auth.token.refresh.failed",
            request=request,
            metadata={
                "status_code": status.HTTP_401_UNAUTHORIZED,
                "result": "failure",
                "severity": "warning",
                "reason": "refresh_session_not_found",
                "session_id": session_id,
            },
        )
        await db_session.commit()
        raise _unauthorized("Refresh session is not valid")

    user = await _repository.get_user_by_id(db_session, user_id=session_record.user_id)
    if user is None:
        await _session_repository.mark_session_revoked(
            db_session,
            session_id=session_record.session_id,
            revoked_at=_now_utc(),
            reason="user_missing",
        )
        await _record_auth_audit(
            db_session,
            organization_id=audit_org_id,
            user_id=None,
            action="auth.token.refresh.failed",
            request=request,
            metadata={
                "status_code": status.HTTP_401_UNAUTHORIZED,
                "result": "failure",
                "severity": "warning",
                "reason": "unknown_principal",
                "session_id": session_id,
            },
        )
        await db_session.commit()
        raise _unauthorized("Unknown principal")

    if not user.is_active:
        # 0.9.0 (R09-10): a deactivated user (SCIM or admin) cannot refresh; every session of
        # the user is revoked (cached principals are dropped on commit).
        await _session_repository.mark_user_sessions_revoked(
            db_session, user_id=user.id, revoked_at=_now_utc(), reason="user_inactive"
        )
        await _record_auth_audit(
            db_session,
            organization_id=session_record.organization_id,
            user_id=user.id,
            action="auth.token.refresh.failed",
            request=request,
            metadata={
                "status_code": status.HTTP_401_UNAUTHORIZED,
                "result": "failure",
                "severity": "warning",
                "reason": "user_inactive",
                "session_id": session_id,
            },
        )
        await db_session.commit()
        raise _unauthorized("Refresh session is not valid")

    if _is_account_locked(user):
        await _record_auth_audit(
            db_session,
            organization_id=session_record.organization_id,
            user_id=user.id,
            action="auth.token.refresh.failed",
            request=request,
            metadata={
                "status_code": status.HTTP_423_LOCKED,
                "result": "failure",
                "severity": "warning",
                "reason": "account_locked",
                "session_id": session_id,
            },
        )
        await db_session.commit()
        raise HTTPException(status_code=status.HTTP_423_LOCKED, detail="Account is locked")

    if session_record.revoked_at is not None:
        if session_record.revoked_reason == "rotated":
            await _refuse_refresh_reuse(db_session, request, session_record, user)

        await _record_auth_audit(
            db_session,
            organization_id=session_record.organization_id,
            user_id=user.id,
            action="auth.token.refresh.failed",
            request=request,
            metadata={
                "status_code": status.HTTP_401_UNAUTHORIZED,
                "result": "failure",
                "severity": "warning",
                "reason": "refresh_session_revoked",
                "session_id": session_id,
            },
        )
        await db_session.commit()
        raise _unauthorized("Refresh session is not valid")

    org_claim = claims.get("org_id")
    organization_id = _trim_to_none(org_claim if isinstance(org_claim, str) else None)
    if organization_id is None:
        organization_id = str(session_record.organization_id)

    if organization_id != str(session_record.organization_id):
        await _record_auth_audit(
            db_session,
            organization_id=session_record.organization_id,
            user_id=user.id,
            action="auth.token.refresh.failed",
            request=request,
            metadata={
                "status_code": status.HTTP_403_FORBIDDEN,
                "result": "failure",
                "severity": "warning",
                "reason": "membership_access_denied",
                "session_id": session_id,
            },
        )
        await db_session.commit()
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Cross-organization access is not allowed",
        )

    membership = _select_active_membership(user, organization_id=organization_id)
    try:
        await mfa_login.check_refresh(
            db_session,
            session_record=session_record,
            user=user,
            organization_id=membership.organization_id,
        )
    except HTTPException as exc:
        await _record_auth_audit(
            db_session,
            organization_id=session_record.organization_id,
            user_id=user.id,
            action="auth.token.refresh.failed",
            request=request,
            metadata={
                "status_code": exc.status_code,
                "result": "failure",
                "severity": "warning",
                "reason": exc.detail["code"] if isinstance(exc.detail, dict) else "mfa",
                "session_id": session_id,
            },
        )
        await db_session.commit()
        raise
    await _session_repository.update_last_used(
        db_session,
        refresh_token_hash=token_hash,
        last_used_at=_now_utc(),
    )
    rotated = await _session_repository.mark_token_revoked(
        db_session,
        refresh_token_hash=token_hash,
        revoked_at=_now_utc(),
        reason="rotated",
    )
    if rotated == 0:
        # 1.0.0 (B2-02): a concurrent refresh with the same token rotated it first (the
        # conditional update matched no row), so this request is a reuse, not a second child.
        await _refuse_refresh_reuse(db_session, request, session_record, user)

    next_session_id = session_record.session_id
    next_refresh_token = create_app_refresh_token(
        subject=str(user.id),
        session_id=str(next_session_id),
        role=membership.role,
        organization_id=str(membership.organization_id),
        email=user.email,
    )
    next_access_token = create_app_access_token(
        subject=str(user.id),
        session_id=str(next_session_id),
        role=membership.role,
        organization_id=str(membership.organization_id),
        email=user.email,
    )
    _set_refresh_cookie(response, next_refresh_token)
    next_refresh_jti = str(decode_app_refresh_token(next_refresh_token)["jti"])
    await _session_repository.create_session(
        db_session,
        organization_id=membership.organization_id,
        user_id=user.id,
        session_id=next_session_id,
        refresh_token_hash=_hash_refresh_token(next_refresh_token),
        refresh_token_jti=next_refresh_jti,
        device_name=session_record.device_name,
        user_agent=session_record.user_agent,
        ip_address=session_record.ip_address,
        expires_at=_now_utc() + timedelta(seconds=settings.app_auth_refresh_token_ttl_seconds),
        # 0.9.0 (R09-02): rotation keeps how the session was opened and its MFA mark.
        auth_method=session_record.auth_method,
        mfa_verified_at=session_record.mfa_verified_at,
        # 1.0.0 (B1): and the SSO organisation (server state only, never the request).
        sso_organization_id=session_record.sso_organization_id,
    )
    await _record_auth_audit(
        db_session,
        organization_id=membership.organization_id,
        user_id=user.id,
        action="auth.token.refresh.succeeded",
        request=request,
        metadata={
            "status_code": status.HTTP_200_OK,
            "result": "success",
            "severity": "info",
            "session_id": str(next_session_id),
            "previous_session_id": session_id,
        },
    )
    await db_session.commit()

    return _build_refresh_response(
        user=user,
        membership=membership,
        access_token=next_access_token,
        session_id=next_session_id,
    )


@router.post("/logout", response_model=AuthLogoutResponse)
async def logout(
    request: Request,
    response: Response,
    db_session: Annotated[AsyncSession, Depends(get_db_session)],
    payload: AuthLogoutRequest | None = None,
) -> AuthLogoutResponse:
    enforce_cookie_request_origin(request, endpoint="logout")
    raw_refresh_token = _trim_to_none(request.cookies.get(_REFRESH_COOKIE_NAME))
    if raw_refresh_token is None and payload is not None:
        raw_refresh_token = _trim_to_none(payload.refresh_token)
    audit_org_id: UUID | None = None
    audit_user_id: UUID | None = None
    audit_session_id: str | None = None

    if raw_refresh_token is not None:
        try:
            claims = decode_app_refresh_token(raw_refresh_token)
            audit_org_id = _organization_uuid_from_claim(claims)
            audit_session_id = _session_id_from_claims(claims)
            await _enforce_auth_rate_limit(
                action="logout",
                key_parts=[audit_session_id or _hash_refresh_token(raw_refresh_token)],
                limit=settings.rate_limit_auth_logout_requests,
                window_seconds=settings.rate_limit_window_seconds,
            )
            subject = claims.get("sub")
            if isinstance(subject, str) and subject.strip():
                audit_user = await _resolve_user_from_subject(db_session, subject=subject.strip())
                if audit_user is not None:
                    audit_user_id = audit_user.id
            token_hash = _hash_refresh_token(raw_refresh_token)
            session_record = await _session_repository.get_session_by_token_hash(
                db_session, refresh_token_hash=token_hash
            )
            if session_record is not None:
                await _session_repository.mark_session_revoked(
                    db_session,
                    session_id=session_record.session_id,
                    revoked_at=_now_utc(),
                    reason="logout",
                )
        except AuthenticationError:
            # Logout remains idempotent for malformed/expired tokens.
            pass

    _clear_refresh_cookie(response)
    await _record_auth_audit(
        db_session,
        organization_id=audit_org_id,
        user_id=audit_user_id,
        action="auth.logout.completed",
        request=request,
        metadata={
            "status_code": status.HTTP_200_OK,
            "result": "success",
            "severity": "info",
            "session_id": audit_session_id,
            "token_present": raw_refresh_token is not None,
        },
    )
    await db_session.commit()
    return AuthLogoutResponse(success=True)


@router.post("/logout-all", response_model=AuthLogoutResponse)
async def logout_all_devices(
    request: Request,
    response: Response,
    principal: Annotated[AuthenticatedPrincipal, Depends(get_current_principal)],
    db_session: Annotated[AsyncSession, Depends(get_db_session)],
) -> AuthLogoutResponse:
    user_id = UUID(principal.user_id)
    await _enforce_auth_rate_limit(
        action="logout_all",
        key_parts=[str(user_id)],
        limit=settings.rate_limit_auth_logout_requests,
        window_seconds=settings.rate_limit_window_seconds,
    )
    await _session_repository.mark_user_sessions_revoked(
        db_session,
        user_id=user_id,
        revoked_at=_now_utc(),
        reason="logout_all",
    )
    await _record_auth_audit(
        db_session,
        organization_id=UUID(principal.organization_id) if principal.organization_id else None,
        user_id=user_id,
        action="auth.logout_all.completed",
        request=request,
        metadata={
            "status_code": status.HTTP_200_OK,
            "result": "success",
            "severity": "info",
        },
    )
    _clear_refresh_cookie(response)
    await db_session.commit()
    return AuthLogoutResponse(success=True)


@router.get("/session", response_model=AuthCurrentSessionResponse)
async def current_session(
    request: Request,
    principal: Annotated[AuthenticatedPrincipal, Depends(get_current_principal)],
    db_session: Annotated[AsyncSession, Depends(get_db_session)],
) -> AuthCurrentSessionResponse:
    access_token = _extract_bearer_token_from_request(request)
    if access_token is None:
        raise _unauthorized("Missing bearer token")

    claims = decode_app_access_token(access_token)
    session_id_value = _session_id_from_claims(claims)
    if session_id_value is None:
        raise _unauthorized("Token session is missing")
    try:
        session_uuid = UUID(session_id_value)
    except ValueError as exc:
        raise _unauthorized("Token session is missing") from exc
    exp = claims.get("exp")
    if not isinstance(exp, int):
        raise _unauthorized("Token expiration is invalid")
    access_token_expires_in = max(0, int(exp - time()))

    user = await _repository.get_user_by_id(db_session, user_id=UUID(principal.user_id))
    if user is None:
        raise _unauthorized("Unknown principal")

    membership = _select_active_membership(user, organization_id=principal.organization_id)
    return _session_claims_to_response(
        user=user,
        membership=membership,
        session_id=session_uuid,
        access_token_expires_in=access_token_expires_in,
    )


@router.get("/sessions", response_model=AuthActiveSessionListResponse)
async def list_active_sessions(
    principal: Annotated[AuthenticatedPrincipal, Depends(get_current_principal)],
    db_session: Annotated[AsyncSession, Depends(get_db_session)],
    limit: int = 20,
    offset: int = 0,
) -> AuthActiveSessionListResponse:
    user_id = UUID(principal.user_id)
    limit = max(1, min(limit, 100))
    offset = max(0, offset)
    items = await _session_repository.list_active_sessions_for_user(
        db_session,
        user_id=user_id,
        limit=limit,
        offset=offset,
    )
    total = await _session_repository.count_active_sessions_for_user(
        db_session,
        user_id=user_id,
    )
    return AuthActiveSessionListResponse(
        total=total,
        items=[
            AuthActiveSessionResponse(
                session_id=str(item.session_id),
                device_name=item.device_name,
                user_agent=item.user_agent,
                ip_address=item.ip_address,
                created_at=item.created_at,
                last_used_at=item.last_used_at,
                expires_at=item.expires_at,
                revoked_at=item.revoked_at,
                revoked_reason=item.revoked_reason,
            )
            for item in items
        ],
    )


@router.get("/effective-permissions", response_model=AuthEffectivePermissionsResponse)
async def get_effective_permissions(
    principal: Annotated[AuthenticatedPrincipal, Depends(get_current_principal)],
    db_session: Annotated[AsyncSession, Depends(get_db_session)],
) -> AuthEffectivePermissionsResponse:
    """Return the caller's resolved permission set, accounting for custom roles."""
    custom_role_id: UUID | None = None
    if principal.organization_id:
        try:
            org_uuid = UUID(principal.organization_id)
            user_uuid = UUID(principal.user_id)
        except ValueError:
            org_uuid = None
            user_uuid = None

        if org_uuid and user_uuid:
            result = await db_session.execute(
                select(OrganizationMember.custom_role_id).where(
                    OrganizationMember.organization_id == org_uuid,
                    OrganizationMember.user_id == user_uuid,
                )
            )
            row = result.scalar_one_or_none()
            if row is not None:
                custom_role_id = row

    if principal.api_key_permissions is not None:
        permissions = sorted(principal.api_key_permissions)
        return AuthEffectivePermissionsResponse(
            permissions=permissions,
            role="",
            custom_role_id=None,
        )

    user_perms = await _permission_service.get_user_permissions(
        db_session,
        roles=list(principal.roles or []),
        custom_role_id=custom_role_id,
    )
    role = principal.roles[0] if principal.roles else ""
    return AuthEffectivePermissionsResponse(
        permissions=sorted(user_perms),
        role=role,
        custom_role_id=str(custom_role_id) if custom_role_id else None,
    )


# SSO / SAML routes live in ``auth_sso.py`` (0.9.0, R09-10).
