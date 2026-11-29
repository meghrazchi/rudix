"""Account lockout rule shared by password login and second-factor checks.

Five failed attempts (password or MFA code) lock the account for 15 minutes, the rule login
has always applied; a successful login resets the counter.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from app.models.user import User

MAX_FAILED_ATTEMPTS = 5
LOCK_DURATION = timedelta(minutes=15)


def now_utc() -> datetime:
    return datetime.now(UTC)


def is_account_locked(user: User) -> bool:
    if user.account_locked_until is None:
        return False
    locked_until = user.account_locked_until
    if locked_until.tzinfo is None:
        locked_until = locked_until.replace(tzinfo=UTC)
    return locked_until > now_utc()


def lock_account(user: User) -> None:
    user.account_locked_at = now_utc()
    user.account_locked_until = now_utc() + LOCK_DURATION
    user.password_state = "locked"


def register_failed_attempt(user: User) -> bool:
    """Count one failure; return True when this failure locked the account."""
    user.failed_login_attempts += 1
    if user.failed_login_attempts >= MAX_FAILED_ATTEMPTS:
        lock_account(user)
        return True
    return False


def reset_failed_login_state(user: User) -> None:
    user.failed_login_attempts = 0
    user.account_locked_at = None
    user.account_locked_until = None
