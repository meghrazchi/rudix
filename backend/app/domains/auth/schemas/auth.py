from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator


class AuthLoginRequest(BaseModel):
    email: str = Field(min_length=3, max_length=255)
    password: str = Field(min_length=1, max_length=1024)

    @field_validator("email")
    @classmethod
    def validate_email(cls, value: str) -> str:
        normalized = value.strip().lower()
        if "@" not in normalized or normalized.startswith("@") or normalized.endswith("@"):
            raise ValueError("email must be a valid address")
        return normalized


class AuthRefreshRequest(BaseModel):
    refresh_token: str | None = Field(default=None, min_length=1, max_length=8192)


class AuthLogoutRequest(BaseModel):
    refresh_token: str | None = Field(default=None, min_length=1, max_length=8192)


class AuthSessionResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int
    user_id: str
    email: str
    role: str
    organization_id: str | None = None
    organization_name: str | None = None
    session_id: str
    # 0.9.0 (R09-02), additive: discriminates the login response union; always false here.
    mfa_required: Literal[False] = False
    # Set (and only then serialised) while the organisation requires MFA and the member is in
    # the grace period; other users get the pre-0.9.0 body plus ``mfa_required: false``.
    mfa_enrolment_due_at: datetime | None = Field(default=None, exclude_if=lambda v: v is None)


MfaMethod = Literal["totp", "recovery_code"]
_DEFAULT_MFA_METHODS: tuple[MfaMethod, ...] = ("totp", "recovery_code")


class AuthMfaChallengeResponse(BaseModel):
    """``POST /auth/login`` when a second factor (or enrolment) is needed (0.9.0, R09-02)."""

    mfa_required: Literal[True] = True
    challenge_token: str
    methods: list[MfaMethod] = Field(default_factory=lambda: list(_DEFAULT_MFA_METHODS))
    expires_in: int
    # True: the organisation requires MFA and the grace period ended; enrol with the token.
    enrolment_required: bool = False


# Discriminated by the ``mfa_required`` literal (false: session, true: challenge). No OpenAPI
# ``discriminator`` mapping: its keys are strings ("true"/"false"), which generated clients
# would type as strings while the body carries booleans.
AuthLoginResponse = AuthSessionResponse | AuthMfaChallengeResponse


class AuthRefreshResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int
    user_id: str
    email: str
    role: str
    organization_id: str | None = None
    organization_name: str | None = None
    session_id: str


class AuthCurrentSessionResponse(BaseModel):
    session_id: str
    user_id: str
    email: str
    role: str
    organization_id: str | None = None
    organization_name: str | None = None
    access_token_expires_in: int


class AuthActiveSessionResponse(BaseModel):
    session_id: str
    device_name: str | None = None
    user_agent: str | None = None
    ip_address: str | None = None
    created_at: datetime
    last_used_at: datetime | None = None
    expires_at: datetime
    revoked_at: datetime | None = None
    revoked_reason: str | None = None


class AuthActiveSessionListResponse(BaseModel):
    items: list[AuthActiveSessionResponse]
    total: int


class AuthLogoutResponse(BaseModel):
    success: bool = True


class AuthEffectivePermissionsResponse(BaseModel):
    permissions: list[str]
    role: str
    custom_role_id: str | None = None
