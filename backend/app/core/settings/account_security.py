"""Account security settings (0.9.0): verification, recovery, MFA, SAML and SCIM.

S1 adds the module, the token retention window, and the startup validation hook; A1, A2, and
A3 add their fields under their markers and their checks in :func:`validate_account_security`.
Every default keeps the behaviour before 0.9.0.
"""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Literal

from pydantic import BaseModel, Field, SecretStr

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
    # Multi-factor authentication (R09-02). TOTP (RFC 6238, SHA-1, 6 digits, 30 s steps).
    auth_mfa_enabled: bool = True
    auth_mfa_issuer: str = Field(default="Rudix", min_length=1, max_length=64)
    auth_mfa_totp_window_steps: int = Field(default=1, ge=0, le=2)
    auth_mfa_challenge_ttl_seconds: int = Field(default=300, ge=60, le=900)
    auth_mfa_max_attempts: int = Field(default=5, ge=1, le=10)
    # None: the connector credential key (or the app secret in development and test).
    auth_mfa_encryption_key: SecretStr | None = None
    auth_mfa_encryption_key_id: str = Field(default="mfa-v1", min_length=1, max_length=128)
    auth_mfa_recovery_code_count: int = Field(default=10, ge=5, le=20)
    # mfa_enrolled: users with a factor step up for sensitive actions; required: everyone must
    # (users without a factor are refused); off: no step-up.
    auth_step_up_mode: Literal["off", "mfa_enrolled", "required"] = "mfa_enrolled"
    auth_step_up_ttl_seconds: int = Field(default=300, ge=60, le=900)
    # 1.1.0 (R11-09): lifetime of the single-use token ``POST /auth/reauthenticate`` returns
    # after a password check, for users who re-authenticate without a second factor.
    auth_reauth_ttl_seconds: int = Field(default=600, ge=60, le=600)

    # v090-A3
    # SAML response validation (R09-10). Signatures are required; false is accepted only when
    # ENVIRONMENT is development or test. SHA-1 signature and digest methods are refused unless
    # allowed. IdP-initiated responses (no InResponseTo) stay allowed for compatibility; the
    # docs recommend false.
    sso_saml_require_signature: bool = True
    sso_saml_allow_sha1: bool = False
    sso_saml_allow_idp_initiated: bool = True
    sso_saml_clock_skew_seconds: int = Field(default=120, ge=0, le=600)
    sso_saml_request_ttl_seconds: int = Field(default=600, ge=60, le=3600)
    # Legacy: put the access token in the SSO callback redirect URL. Deprecated in 0.9.0,
    # kept in 1.0.0, removal 1.1.0; the callback page now refreshes with the cookie.
    sso_callback_token_in_url: bool = False

    # v100-B1
    # SSO initiate (1.0.0): each call stores a ``saml_request`` token, so it is limited per
    # client IP and per organisation (sliding one-minute windows) before anything is written.
    sso_initiate_rate_limit_per_ip_per_minute: int = Field(default=20, ge=1, le=10000)
    sso_initiate_rate_limit_per_org_per_minute: int = Field(default=300, ge=1, le=100000)

    # v100-B2
    # Security review (1.0.0, R10-04): an SSO session opened by an organisation that is not the
    # identity's home organisation serves only that organisation and cannot change the identity
    # (MFA, recovery codes, account deletion). False keeps the 0.9.0 behaviour.
    sso_restrict_foreign_identity_sessions: bool = True
    # Security review (1.0.0, B2-13): an administrator may set a member's password only when the
    # identity's home organisation is the administrator's organisation (the password is global).
    # False keeps the 0.9.0 behaviour.
    team_restrict_foreign_identity_password_set: bool = True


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
    if (
        settings.auth_mfa_enabled
        and settings.environment in {Environment.staging, Environment.production}
        and settings.auth_mfa_encryption_key is None
        and settings.connector_credential_encryption_key is None
    ):
        raise ValueError(
            "AUTH_MFA_ENCRYPTION_KEY or CONNECTOR_CREDENTIAL_ENCRYPTION_KEY is required in "
            "staging and production when AUTH_MFA_ENABLED is true"
        )
    # v090-A3
    if not settings.sso_saml_require_signature and settings.environment not in {
        Environment.development,
        Environment.test,
    }:
        raise ValueError(
            "SSO_SAML_REQUIRE_SIGNATURE=false is only allowed when ENVIRONMENT is development "
            "or test"
        )
