"""Request and response contracts of ``/auth/mfa`` and the owner reset (0.9.0, R09-02)."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, model_validator

from app.domains.auth.schemas.auth import AuthSessionResponse

_CODE = Field(default=None, min_length=6, max_length=16)
_RECOVERY = Field(default=None, min_length=10, max_length=32)
_TOKEN = Field(min_length=16, max_length=256)


class _CodeOrRecovery(BaseModel):
    code: str | None = _CODE
    recovery_code: str | None = _RECOVERY

    @model_validator(mode="after")
    def _exactly_one(self) -> _CodeOrRecovery:
        if (self.code is None) == (self.recovery_code is None):
            raise ValueError("send exactly one of code or recovery_code")
        return self


class MfaStatusResponse(BaseModel):
    enabled: bool
    enrolled: bool
    pending_enrolment: bool
    factor_type: Literal["totp"] | None = None
    confirmed_at: datetime | None = None
    last_used_at: datetime | None = None
    recovery_codes_remaining: int = 0
    # The active organisation's requirement and, during the grace period, its due date.
    organization_mfa_required: bool = False
    enrolment_due_at: datetime | None = None
    step_up_mode: Literal["off", "mfa_enrolled", "required"]
    step_up_required: bool


class MfaEnrollRequest(BaseModel):
    password: str = Field(min_length=1, max_length=1024)


class MfaEnrollResponse(BaseModel):
    secret: str
    otpauth_uri: str
    expires_in: int


class MfaConfirmRequest(BaseModel):
    code: str = Field(min_length=6, max_length=16)


class MfaRecoveryCodesResponse(BaseModel):
    recovery_codes: list[str]


class MfaVerifyRequest(_CodeOrRecovery):
    challenge_token: str = _TOKEN


class MfaEnrolmentStartRequest(BaseModel):
    challenge_token: str = _TOKEN


class MfaEnrolmentConfirmRequest(BaseModel):
    challenge_token: str = _TOKEN
    code: str = Field(min_length=6, max_length=16)


class MfaEnrolmentCompleteResponse(AuthSessionResponse):
    """The session opened by enrolment at login, with the recovery codes (shown once)."""

    recovery_codes: list[str]


class MfaStepUpRequest(_CodeOrRecovery):
    pass


class MfaStepUpResponse(BaseModel):
    step_up_token: str
    expires_in: int


class MfaDisableResponse(BaseModel):
    disabled: bool


class MfaErrorResponse(BaseModel):
    """Error body (under ``detail``) of MFA and step-up refusals."""

    code: Literal[
        "mfa_required",
        "mfa_enrolment_required",
        "step_up_required",
        "step_up_requires_mfa",
        "invalid_mfa_code",
        "invalid_or_expired_token",
        "mfa_required_by_policy",
        "mfa_already_enrolled",
        "mfa_not_enrolled",
        "invalid_password",
        "password_required",
        "enrol_before_requiring",
        "mfa_unavailable",
    ]
    message: str
    action: str | None = None


class TeamMemberMfaResetRequest(BaseModel):
    reason: str = Field(min_length=3, max_length=500)


class TeamMemberMfaResetResponse(BaseModel):
    member_id: str
    user_id: str
    factors_removed: int
    sessions_revoked: int
