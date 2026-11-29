"""Email verification and password reset (0.9.0, A1, R09-01).

The HTTP side (``interfaces/http/auth_account.py``) only rate-limits and enqueues; the mail
functions here run in the worker (``workers/account_tasks.py``). They look the user up, mint a
single-use token through ``one_time_tokens``, and send through ``EmailService`` directly, so
the raw token exists only in the outgoing message: never in task arguments, ``FailedJob``
rows, logs, delivery logs, or token metadata. Logs carry a short email hash, not the address.

Links put the token in the URL fragment (``/reset-password#token=...``): browsers never send
the fragment to a server or in ``Referer``.

Eligibility (skipped silently otherwise, so the response never depends on it):

* reset: active users with a password. Users without one (SSO-only, SCIM, invitations not
  yet accepted) sign in through their identity provider or the invitation link.
* verification: active users provisioned by Rudix (``provisioned_by == "manual"``) whose
  address was never proven. SSO and SCIM users count as verified.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Literal
from uuid import UUID

from argon2 import PasswordHasher
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.passwords import hash_password
from app.auth.repository import AuthRepository
from app.auth.session_repository import AuthSessionRepository
from app.core.config import settings
from app.core.logging import get_logger
from app.core.metrics_auth import AccountEvent, record_account_event
from app.domains.auth.repositories.one_time_tokens import OneTimeTokenRepository
from app.domains.auth.schemas.one_time_tokens import OneTimeTokenPurpose
from app.domains.auth.services import one_time_tokens, password_policy
from app.domains.email.services.email_service import EmailService
from app.models.auth_one_time_token import AuthOneTimeToken
from app.models.enums import EmailEventType
from app.models.user import User

_logger = get_logger("events.auth.account")
_repository = AuthRepository()
_session_repository = AuthSessionRepository()
_token_repository = OneTimeTokenRepository()

MailOutcome = Literal["sent", "skipped", "failed"]


class InvalidOrExpiredToken(Exception):
    """Unknown, expired, consumed, or wrong-purpose token: one error for every case."""


class PasswordPolicyFailed(Exception):
    def __init__(self, violations: list[password_policy.PasswordViolation]) -> None:
        super().__init__("password policy failed")
        self.violations = violations


@dataclass(frozen=True)
class AccountChange:
    """Who a consumed token changed (for audit and the follow-up email)."""

    user_id: UUID
    organization_id: UUID | None
    email: str
    display_name: str | None


def email_hash(email: str) -> str:
    """SHA-256 of the normalized address: rate-limit keys and logs never hold the address."""
    return hashlib.sha256(email.strip().lower().encode("utf-8")).hexdigest()


def short_email_hash(email: str) -> str:
    return email_hash(email)[:12]


def _now() -> datetime:
    return one_time_tokens.clock()


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


def _frontend_url(path: str) -> str:
    return str(settings.frontend_base_url).rstrip("/") + path


def can_reset_password(user: User) -> bool:
    return bool(user.is_active) and user.hashed_password is not None


def needs_verification(user: User) -> bool:
    return (
        bool(user.is_active) and user.provisioned_by == "manual" and user.email_verified_at is None
    )


def verification_blocks_login(user: User) -> bool:
    """True when sign-in must wait for verification (``AUTH_EMAIL_VERIFICATION_REQUIRED``).

    Users created before ``AUTH_EMAIL_VERIFICATION_ENFORCED_FROM`` are grandfathered; SSO
    and SCIM users (any ``provisioned_by`` other than ``manual``) count as verified.
    """
    enforced_from = settings.auth_email_verification_enforced_from
    if not settings.auth_email_verification_required or enforced_from is None:
        return False
    if user.provisioned_by != "manual" or user.email_verified_at is not None:
        return False
    if user.created_at is None:
        return False
    return _aware(user.created_at) >= _aware(enforced_from)


async def _recent_token_count(session: AsyncSession, *, user_id: UUID, purpose: str) -> int:
    since = _now() - timedelta(seconds=settings.rate_limit_auth_recovery_window_seconds)
    result = await session.execute(
        select(func.count())
        .select_from(AuthOneTimeToken)
        .where(
            AuthOneTimeToken.user_id == user_id,
            AuthOneTimeToken.purpose == purpose,
            AuthOneTimeToken.created_at >= since,
        )
    )
    return int(result.scalar_one())


async def _deliver(
    session: AsyncSession,
    *,
    email: str,
    ip: str | None,
    purpose: OneTimeTokenPurpose,
    email_service: EmailService | None,
) -> MailOutcome:
    is_reset = purpose == OneTimeTokenPurpose.password_reset
    sent_event: AccountEvent = "reset_sent" if is_reset else "verification_sent"
    log_context = {"purpose": purpose.value, "email_hash": short_email_hash(email)}
    user = await _repository.get_user_by_email(session, email=email.strip().lower())
    eligible = user is not None and (
        can_reset_password(user) if is_reset else needs_verification(user)
    )
    if user is None or not eligible or user.organization_id is None:
        _logger.info("auth.account.mail_skipped", reason="not_eligible", **log_context)
        record_account_event(sent_event, "skipped")
        return "skipped"
    recent = await _recent_token_count(session, user_id=user.id, purpose=purpose.value)
    if recent >= settings.rate_limit_auth_recovery_email_requests:
        _logger.info("auth.account.mail_skipped", reason="worker_cap", **log_context)
        record_account_event(sent_event, "skipped")
        return "skipped"

    await one_time_tokens.revoke_for_user(session, user_id=user.id, purpose=purpose)
    ttl = (
        settings.auth_password_reset_token_ttl_seconds
        if is_reset
        else settings.auth_email_verification_token_ttl_seconds
    )
    raw_token = await one_time_tokens.issue(
        session,
        purpose=purpose,
        user_id=user.id,
        organization_id=user.organization_id,
        ttl_seconds=ttl,
        created_ip=(ip or None) and ip[:64],
    )
    path = "/reset-password" if is_reset else "/verify-email"
    context: dict[str, object] = {
        "action_url": _frontend_url(f"{path}#token={raw_token}"),
        "recipient_name": user.display_name,
        "expiry_minutes": ttl // 60,
        "expiry_hours": max(1, ttl // 3600),
    }
    service = email_service or EmailService()
    sent = await service.send_email(
        session,
        organization_id=user.organization_id,
        user_id=user.id,
        recipient_email=user.email,
        event_type=EmailEventType.password_reset if is_reset else EmailEventType.email_verification,
        template_name="password_reset.html" if is_reset else "verify_email.html",
        template_context=context,
        subject="Reset your Rudix password" if is_reset else "Confirm your email address",
    )
    del raw_token, context
    if not sent:
        _logger.warning("auth.account.mail_failed", user_id=str(user.id), **log_context)
        record_account_event(sent_event, "failure")
        return "failed"
    _logger.info("auth.account.mail_sent", user_id=str(user.id), **log_context)
    record_account_event(sent_event, "success")
    return "sent"


async def send_password_reset(
    session: AsyncSession,
    *,
    email: str,
    ip: str | None,
    email_service: EmailService | None = None,
) -> MailOutcome:
    """Worker step for ``POST /auth/forgot-password``; the caller commits."""
    return await _deliver(
        session,
        email=email,
        ip=ip,
        purpose=OneTimeTokenPurpose.password_reset,
        email_service=email_service,
    )


async def send_verification(
    session: AsyncSession,
    *,
    email: str,
    ip: str | None,
    email_service: EmailService | None = None,
) -> MailOutcome:
    """Worker step for ``POST /auth/resend-verification``; the caller commits."""
    return await _deliver(
        session,
        email=email,
        ip=ip,
        purpose=OneTimeTokenPurpose.email_verification,
        email_service=email_service,
    )


async def lookup_user_organization(session: AsyncSession, *, email: str) -> UUID | None:
    """Home organisation of the user with ``email`` (the worker binds it before writing)."""
    result = await session.execute(
        select(User.organization_id).where(User.email == email.strip().lower())
    )
    return result.scalar_one_or_none()


def _change_from(user: User) -> AccountChange:
    return AccountChange(
        user_id=user.id,
        organization_id=user.organization_id,
        email=user.email,
        display_name=user.display_name,
    )


async def _usable_token(
    session: AsyncSession, *, purpose: OneTimeTokenPurpose, raw_token: str
) -> AuthOneTimeToken:
    token = None
    if raw_token:
        token = await _token_repository.find_usable(
            session,
            token_hash=one_time_tokens.hash_token(raw_token),
            purpose=purpose.value,
            now=_now(),
        )
    if token is None or token.user_id is None:
        record_account_event("token_rejected", "failure")
        _logger.info("auth.account.token_rejected", purpose=purpose.value)
        raise InvalidOrExpiredToken
    return token


async def _consume(
    session: AsyncSession, *, purpose: OneTimeTokenPurpose, raw_token: str, user_id: UUID
) -> None:
    consumed = await one_time_tokens.consume(
        session, purpose=purpose, raw_token=raw_token, user_id=user_id
    )
    if consumed is None:
        # Lost a race with another use of the same link.
        record_account_event("token_rejected", "failure")
        raise InvalidOrExpiredToken


async def _token_user(session: AsyncSession, token: AuthOneTimeToken) -> User:
    user = await session.get(User, token.user_id) if token.user_id is not None else None
    if user is None or not user.is_active:
        record_account_event("token_rejected", "failure")
        raise InvalidOrExpiredToken
    return user


async def reset_password(
    session: AsyncSession,
    *,
    raw_token: str,
    new_password: str,
    hasher: PasswordHasher,
) -> AccountChange:
    """Consume a reset token and set the password; the caller audits and commits.

    The policy runs first and the token is consumed only on success, so a rejected password
    leaves the link usable. Every session of the user and every other reset token is revoked.
    """
    purpose = OneTimeTokenPurpose.password_reset
    token = await _usable_token(session, purpose=purpose, raw_token=raw_token)
    user = await _token_user(session, token)
    violations = password_policy.validate(new_password, email=user.email)
    if violations:
        record_account_event("reset_completed", "failure")
        raise PasswordPolicyFailed(violations)
    await _consume(session, purpose=purpose, raw_token=raw_token, user_id=user.id)

    now = _now()
    user.hashed_password = hash_password(new_password, hasher)
    user.password_state = "active"
    user.password_changed_at = now
    user.failed_login_attempts = 0
    user.account_locked_at = None
    user.account_locked_until = None
    # Cached principal snapshots of the user are dropped after commit (mark_dirty).
    await _session_repository.mark_user_sessions_revoked(
        session, user_id=user.id, revoked_at=now, reason="password_reset"
    )
    await one_time_tokens.revoke_for_user(session, user_id=user.id, purpose=purpose)
    record_account_event("reset_completed", "success")
    _logger.info("auth.account.password_reset", user_id=str(user.id))
    return _change_from(user)


async def verify_email(session: AsyncSession, *, raw_token: str) -> AccountChange:
    """Consume a verification token and set ``users.email_verified_at``; the caller commits."""
    purpose = OneTimeTokenPurpose.email_verification
    token = await _usable_token(session, purpose=purpose, raw_token=raw_token)
    user = await _token_user(session, token)
    await _consume(session, purpose=purpose, raw_token=raw_token, user_id=user.id)
    if user.email_verified_at is None:
        user.email_verified_at = _now()
    await one_time_tokens.revoke_for_user(session, user_id=user.id, purpose=purpose)
    record_account_event("email_verified", "success")
    _logger.info("auth.account.email_verified", user_id=str(user.id))
    return _change_from(user)
