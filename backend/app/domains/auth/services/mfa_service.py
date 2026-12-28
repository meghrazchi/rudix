"""Multi-factor authentication: enrolment, second-factor checks, codes, reset (R09-02).

The TOTP secret exists in clear only in :meth:`MfaService.start_enrolment`'s return value
(shown once to the user) and transiently while a code is checked. Recovery codes exist in
clear only in the return value of confirmation and regeneration. Nothing here logs a code,
a secret, or a token; callers own the transaction (nothing here commits).
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Literal
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.passwords import verify_password
from app.core.config import settings
from app.core.logging import get_logger
from app.core.metrics_auth import MfaSecretOperation, record_mfa_event, record_mfa_secret_error
from app.domains.auth.repositories.mfa import MfaRepository
from app.domains.auth.services import lockout, mfa_secrets, totp
from app.domains.email.account.queue import queue_account_locked
from app.models.mfa import UserMfaFactor
from app.models.user import User

SecondFactorMethod = Literal["totp", "recovery_code"]

_logger = get_logger("events.auth.mfa")


class MfaError(Exception):
    """A refused MFA operation with a stable code and HTTP status for the router."""

    def __init__(self, code: str, message: str, *, status_code: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


@dataclass(frozen=True)
class EnrolmentStart:
    secret: str
    otpauth_uri: str
    expires_in: int


@dataclass(frozen=True)
class SecondFactorResult:
    method: SecondFactorMethod
    # True when this failure locked the account (only set on failures).
    locked: bool = False


@dataclass(frozen=True)
class MfaStatus:
    enrolled: bool
    pending: bool
    confirmed_at: datetime | None
    last_used_at: datetime | None
    recovery_codes_remaining: int


def enrolment_ttl_seconds() -> int:
    """A pending enrolment stays confirmable for twice the challenge lifetime."""
    return settings.auth_mfa_challenge_ttl_seconds * 2


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


MFA_UNAVAILABLE_MESSAGE = (
    "Multi-factor authentication is temporarily unavailable. Try again later or contact "
    "your administrator."
)


@contextmanager
def _secret_guard(operation: MfaSecretOperation, user_id: UUID) -> Iterator[None]:
    """Map :class:`MfaSecretError` to a 503 ``mfa_unavailable`` (1.0.0, B1).

    The log line and the metric carry the fixed reason only: no key id, no exception text.
    The failure does not count towards the user's lockout (the code was never checked).
    """
    try:
        yield
    except mfa_secrets.MfaSecretError as exc:
        record_mfa_secret_error(operation, exc.reason)
        _logger.error(
            "auth.mfa.secret_error",
            operation=operation,
            reason=exc.reason,
            user_id=str(user_id),
        )
        raise MfaError("mfa_unavailable", MFA_UNAVAILABLE_MESSAGE, status_code=503) from None


class MfaService:
    def __init__(self, repository: MfaRepository | None = None) -> None:
        self._repository = repository or MfaRepository()

    async def get_active_factor(self, session: AsyncSession, user_id: UUID) -> UserMfaFactor | None:
        return await self._repository.get_factor(session, user_id=user_id, status="active")

    async def has_active_factor(self, session: AsyncSession, user_id: UUID) -> bool:
        return await self._repository.has_active_factor(session, user_id=user_id)

    async def status(self, session: AsyncSession, user_id: UUID) -> MfaStatus:
        active = await self.get_active_factor(session, user_id)
        pending = await self._repository.get_factor(session, user_id=user_id, status="pending")
        remaining = (
            await self._repository.count_unused_codes(session, user_id=user_id) if active else 0
        )
        return MfaStatus(
            enrolled=active is not None,
            pending=pending is not None,
            confirmed_at=active.confirmed_at if active else None,
            last_used_at=active.last_used_at if active else None,
            recovery_codes_remaining=remaining,
        )

    async def start_enrolment(
        self,
        session: AsyncSession,
        *,
        user: User,
        password: str | None,
        password_hasher: object,
        require_password: bool = True,
    ) -> EnrolmentStart:
        """Create a pending factor (replacing an older pending one) and return its secret.

        Authenticated enrolment re-checks the password; enrolment at login passes
        ``require_password=False`` because the password was checked a moment earlier.
        """
        if not settings.auth_mfa_enabled:
            raise MfaError(
                "mfa_disabled", "Multi-factor authentication is disabled.", status_code=409
            )
        if await self.has_active_factor(session, user.id):
            raise MfaError(
                "mfa_already_enrolled",
                "Multi-factor authentication is already set up.",
                status_code=409,
            )
        if require_password:
            if not user.hashed_password:
                raise MfaError(
                    "password_required",
                    "Set a password before setting up multi-factor authentication.",
                    status_code=409,
                )
            if not password or not verify_password(
                password,
                user.hashed_password,
                password_hasher,  # type: ignore[arg-type]
            ):
                record_mfa_event("enrolment_started", "failure")
                raise MfaError("invalid_password", "Password is incorrect.", status_code=400)
        secret = totp.generate_secret()
        with _secret_guard("enrol", user.id):
            encrypted = mfa_secrets.encrypt_secret(secret)
        await self._repository.add_pending_factor(
            session,
            user_id=user.id,
            encrypted_secret=encrypted.ciphertext,
            key_id=encrypted.key_id,
            algorithm=encrypted.algorithm,
        )
        record_mfa_event("enrolment_started")
        _logger.info("auth.mfa.enrolment_started", user_id=str(user.id))
        return EnrolmentStart(
            secret=secret,
            otpauth_uri=totp.otpauth_uri(settings.auth_mfa_issuer, user.email, secret),
            expires_in=enrolment_ttl_seconds(),
        )

    async def confirm_enrolment(
        self, session: AsyncSession, *, user: User, code: str, now: datetime
    ) -> list[str]:
        """Activate the pending factor when ``code`` matches; return the new recovery codes."""
        pending = await self._repository.get_factor(session, user_id=user.id, status="pending")
        if (
            pending is None
            or _aware(pending.created_at) + timedelta(seconds=enrolment_ttl_seconds()) <= now
        ):
            raise MfaError(
                "invalid_or_expired_token",
                "Start the multi-factor setup again.",
                status_code=400,
            )
        with _secret_guard("confirm", user.id):
            step = self._match_totp(pending, code, now=now)
        # The conditional step update also settles two concurrent confirmations: only one
        # activates the factor and issues recovery codes.
        if step is None or not await self._repository.advance_step(
            session, factor_id=pending.id, step=step, used_at=now
        ):
            record_mfa_event("enrolled", "failure")
            raise MfaError("invalid_mfa_code", "The code is not valid.")
        await self._repository.activate(
            session, factor_id=pending.id, user_id=user.id, confirmed_at=now
        )
        codes = await self._replace_codes(session, user_id=user.id, factor_id=pending.id)
        record_mfa_event("enrolled")
        _logger.info("auth.mfa.enrolled", user_id=str(user.id))
        return codes

    async def verify_second_factor(
        self,
        session: AsyncSession,
        *,
        user: User,
        code: str | None,
        recovery_code: str | None,
        now: datetime,
    ) -> SecondFactorResult:
        """Check a TOTP code or a recovery code; on failure count it and raise.

        Success marks the step (or the recovery code) used. A failure increments
        ``users.failed_login_attempts`` with the login lockout rule.
        """
        factor = await self.get_active_factor(session, user.id)
        if factor is None:
            raise MfaError(
                "mfa_not_enrolled", "Multi-factor authentication is not set up.", status_code=409
            )
        if code and not recovery_code:
            with _secret_guard("verify", user.id):
                step = self._match_totp(factor, code, now=now)
            if step is not None and await self._repository.advance_step(
                session, factor_id=factor.id, step=step, used_at=now
            ):
                record_mfa_event("verified")
                return SecondFactorResult(method="totp")
        elif recovery_code and not code:
            with _secret_guard("verify", user.id):
                code_hash = mfa_secrets.hash_recovery_code(recovery_code)
            if code_hash is not None and await self._repository.use_recovery_code(
                session, user_id=user.id, code_hash=code_hash, used_at=now
            ):
                record_mfa_event("recovery_code_used")
                _logger.info("auth.mfa.recovery_code_used", user_id=str(user.id))
                return SecondFactorResult(method="recovery_code")
        locked = lockout.register_failed_attempt(user)
        if locked:
            await queue_account_locked(session, user)
        record_mfa_event("failed", "failure")
        _logger.info("auth.mfa.verify_failed", user_id=str(user.id), locked=locked)
        raise MfaError("invalid_mfa_code", "The code is not valid.")

    async def disable(self, session: AsyncSession, *, user_id: UUID) -> int:
        removed = await self._repository.delete_factors(session, user_id=user_id)
        _logger.info("auth.mfa.disabled", user_id=str(user_id))
        return removed

    async def regenerate_codes(self, session: AsyncSession, *, user_id: UUID) -> list[str]:
        factor = await self.get_active_factor(session, user_id)
        if factor is None:
            raise MfaError(
                "mfa_not_enrolled", "Multi-factor authentication is not set up.", status_code=409
            )
        codes = await self._replace_codes(session, user_id=user_id, factor_id=factor.id)
        _logger.info("auth.mfa.recovery_codes_regenerated", user_id=str(user_id))
        return codes

    async def owner_reset(self, session: AsyncSession, *, target_user_id: UUID) -> int:
        """Remove the target's factors and codes (owner reset or operator script)."""
        removed = await self._repository.delete_factors(session, user_id=target_user_id)
        record_mfa_event("reset_by_owner")
        _logger.info("auth.mfa.reset", user_id=str(target_user_id), factors_removed=removed)
        return removed

    async def _replace_codes(
        self, session: AsyncSession, *, user_id: UUID, factor_id: UUID
    ) -> list[str]:
        with _secret_guard("recovery_codes", user_id):
            codes, hashes = mfa_secrets.generate_recovery_codes(
                settings.auth_mfa_recovery_code_count
            )
        await self._repository.replace_recovery_codes(
            session, user_id=user_id, factor_id=factor_id, code_hashes=hashes
        )
        return codes

    @staticmethod
    def _match_totp(factor: UserMfaFactor, code: str, *, now: datetime) -> int | None:
        secret = mfa_secrets.decrypt_secret(factor.encrypted_secret, key_id=factor.secret_key_id)
        return totp.verify(
            secret,
            code,
            now=now,
            window=settings.auth_mfa_totp_window_steps,
            last_used_step=factor.last_used_step,
        )
