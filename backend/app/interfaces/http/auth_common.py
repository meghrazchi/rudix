"""Helpers shared by the auth routers (``auth.py``, ``auth_account.py``).

Moved unchanged from ``auth.py`` (0.9.0, A1) so new auth routes do not grow that module;
``auth.py`` imports them under the same names.
"""

from __future__ import annotations

import secrets
from uuid import UUID

from fastapi import HTTPException, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.passwords import PasswordHashConfig, build_password_hasher, hash_password
from app.clients import redis_client as redis_module
from app.core.config import RateLimitRedisFailureMode, settings
from app.db.tenant_context import bind_resolved_tenant
from app.domains.admin.services.audit_service import AuditLogService
from app.domains.auth.services.account_recovery_service import verification_blocks_login
from app.models.user import User
from app.rate_limit import sliding_window

_audit_log_service = AuditLogService()

_password_hasher = build_password_hasher(
    PasswordHashConfig(
        memory_cost=settings.app_auth_password_hash_memory_cost_kib,
        time_cost=settings.app_auth_password_hash_time_cost,
        parallelism=settings.app_auth_password_hash_parallelism,
        hash_length=settings.app_auth_password_hash_length,
        salt_length=settings.app_auth_password_salt_length,
    )
)

# 0.9.0 (A1): login verifies the submitted password against this hash when the email is
# unknown or has no password, so the response time does not reveal whether an account
# exists. Created once at import with the configured hasher (same cost as real hashes).
_DUMMY_PASSWORD_HASH = hash_password(secrets.token_urlsafe(24), _password_hasher)


def _normalize_email(email: str) -> str:
    return email.strip().lower()


def _trim_to_none(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    return cleaned or None


def _request_id_from_request(request: Request | None) -> str | None:
    if request is None:
        return None
    return _trim_to_none(request.headers.get("X-Request-ID"))


def _ip_address_from_request(request: Request | None) -> str | None:
    if request is None:
        return None
    forwarded_for = _trim_to_none(request.headers.get("X-Forwarded-For"))
    if forwarded_for:
        first = forwarded_for.split(",", maxsplit=1)[0].strip()
        if first:
            return first
    if request.client and request.client.host:
        return _trim_to_none(request.client.host)
    return None


async def _enforce_auth_rate_limit(
    *,
    action: str,
    key_parts: list[str],
    limit: int,
    window_seconds: int = 60,
) -> None:
    if not settings.is_rate_limit_active:
        return

    redis = redis_module.redis_client
    if redis is None:
        if settings.rate_limit_redis_failure_mode == RateLimitRedisFailureMode.closed:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail={"code": "rate_limiter_unavailable", "message": "Rate limiter unavailable"},
            )
        return

    identity = ":".join(key_parts)
    key = f"rate_limit:v2:{{auth:{action}:{identity}}}:auth:{action}:{identity}"
    result = await sliding_window.check(
        redis, user_key=key, user_limit=limit, window_seconds=max(1, window_seconds)
    )
    if not result.allowed:
        retry_after = result.retry_after_seconds
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail={
                "code": "rate_limit_exceeded",
                "message": f"Rate limit exceeded for auth.{action}",
                "retry_after_seconds": retry_after,
            },
            headers={"Retry-After": str(retry_after)},
        )


async def _record_auth_audit(
    db_session: AsyncSession,
    *,
    organization_id: UUID | None,
    user_id: UUID | None,
    action: str,
    request: Request | None,
    metadata: dict[str, object],
) -> bool:
    if organization_id is None:
        return False
    # Login, refresh, logout, and SSO run before a principal is bound: bind the organisation
    # they resolved so the audit_logs insert passes strict RLS (R04-08 known gap, 0.5.0).
    await bind_resolved_tenant(db_session, organization_id, path="auth_audit")
    enriched_metadata = dict(metadata)
    request_id = _request_id_from_request(request)
    ip_address = _ip_address_from_request(request)
    if ip_address and "ip_address" not in enriched_metadata:
        enriched_metadata["ip_address"] = ip_address
    return await _audit_log_service.record(
        db_session,
        organization_id=organization_id,
        user_id=user_id,
        action=action,
        resource_type="auth_session",
        resource_id=user_id,
        request_id=request_id,
        metadata=enriched_metadata,
    )


async def _reject_unverified_login(
    db_session: AsyncSession, *, user: User, request: Request | None
) -> None:
    """403 ``email_not_verified`` after a correct password when verification is enforced.

    Only for ``AUTH_EMAIL_VERIFICATION_REQUIRED=true``; users created before
    ``AUTH_EMAIL_VERIFICATION_ENFORCED_FROM``, SSO users, and SCIM users pass (0.9.0, A1).
    """
    if not verification_blocks_login(user):
        return
    await _record_auth_audit(
        db_session,
        organization_id=user.organization_id,
        user_id=user.id,
        action="auth.login.blocked",
        request=request,
        metadata={
            "status_code": status.HTTP_403_FORBIDDEN,
            "result": "failure",
            "severity": "warning",
            "reason": "email_not_verified",
        },
    )
    await db_session.commit()
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail={
            "code": "email_not_verified",
            "message": "Confirm your email address before signing in.",
        },
    )
