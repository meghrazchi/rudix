"""Account security settings (0.9.0): verification, recovery, MFA, SAML and SCIM.

S1 adds the module, the token retention window, and the startup validation hook; A1, A2, and
A3 add their fields under their markers and their checks in :func:`validate_account_security`.
Every default keeps the behaviour before 0.9.0.
"""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Literal

from pydantic import BaseModel, Field

from app.core.settings.enums import Environment

if TYPE_CHECKING:
    from app.core.config import Settings


class AccountSecuritySettings(BaseModel):
    # S1: unusable single-use tokens (expired or consumed) are deleted by the daily
    # ``auth.tokens.purge_expired`` task once they are older than this.
    auth_one_time_token_retention_hours: int = Field(default=24, ge=1, le=24 * 90)

    # v090-A1
    # Email verification (R09-01). Off keeps today's behaviour; when on, password users created
    # at or after ``enforced_from`` must verify before signing in (older users count as verified).
    auth_email_verification_required: bool = False
    auth_email_verification_enforced_from: datetime | None = None
    auth_email_verification_token_ttl_seconds: int = Field(default=86400, ge=300, le=604800)
    auth_password_reset_token_ttl_seconds: int = Field(default=1800, ge=300, le=86400)
    # Password policy for reset, invitation accept, and change-password.
    auth_password_min_length: int = Field(default=8, ge=8, le=128)
    auth_password_max_length: int = Field(default=128, ge=16, le=1024)
    auth_password_required_character_classes: int = Field(default=0, ge=0, le=4)
    auth_password_breach_check: Literal["off", "local_list"] = "off"
    # None: the bundled common-password list (app/domains/auth/data/common_passwords.txt).
    auth_password_breach_list_path: str | None = None
    # Recovery endpoints (forgot-password, resend-verification) and invitation acceptance.
    rate_limit_auth_recovery_ip_requests: int = Field(default=10, ge=1, le=10000)
    rate_limit_auth_recovery_email_requests: int = Field(default=3, ge=1, le=10000)
    rate_limit_auth_recovery_window_seconds: int = Field(default=3600, ge=60, le=86400)
    rate_limit_auth_invitation_accept_ip_requests: int = Field(default=20, ge=1, le=10000)

    # v090-A2

    # v090-A3


def validate_account_security(settings: Settings) -> None:
    """Cross-field checks for account security; called from ``Settings.validate_consistency``."""
    # v090-A1
    if (
        settings.auth_email_verification_required
        and settings.auth_email_verification_enforced_from is None
    ):
        raise ValueError(
            "AUTH_EMAIL_VERIFICATION_ENFORCED_FROM is required when "
            "AUTH_EMAIL_VERIFICATION_REQUIRED is true"
        )
    if settings.auth_password_min_length > settings.auth_password_max_length:
        raise ValueError("AUTH_PASSWORD_MIN_LENGTH must not exceed AUTH_PASSWORD_MAX_LENGTH")
    if settings.email_provider == "capture":
        if settings.environment not in {Environment.development, Environment.test}:
            raise ValueError(
                "EMAIL_PROVIDER=capture is only allowed when ENVIRONMENT is development or test"
            )
        if not settings.email_capture_dir:
            raise ValueError("EMAIL_CAPTURE_DIR is required when EMAIL_PROVIDER=capture")
    # v090-A2
    # v090-A3
