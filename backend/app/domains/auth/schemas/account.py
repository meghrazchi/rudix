"""Request and response contracts for account verification and recovery (0.9.0, A1)."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, field_validator

PasswordViolationCode = Literal[
    "too_short",
    "too_long",
    "missing_character_classes",
    "matches_email",
    "breached",
]


class _EmailRequest(BaseModel):
    email: str = Field(min_length=3, max_length=320)

    @field_validator("email")
    @classmethod
    def validate_email(cls, value: str) -> str:
        cleaned = value.strip()
        if "@" not in cleaned or any(ch.isspace() for ch in cleaned):
            raise ValueError("email must be an email address")
        return cleaned


class ForgotPasswordRequest(_EmailRequest):
    pass


class ResendVerificationRequest(_EmailRequest):
    pass


class AccountRequestAcceptedResponse(BaseModel):
    """The same body for every email: known, unknown, inactive, or SSO-only."""

    accepted: Literal[True] = True


class ResetPasswordRequest(BaseModel):
    token: str = Field(min_length=1, max_length=512)
    new_password: str = Field(min_length=1, max_length=1024)


class ResetPasswordResponse(BaseModel):
    reset: Literal[True] = True


class VerifyEmailRequest(BaseModel):
    token: str = Field(min_length=1, max_length=512)


class VerifyEmailResponse(BaseModel):
    verified: Literal[True] = True


class InvalidTokenError(BaseModel):
    """``400`` body for every unusable token (unknown, expired, consumed, wrong purpose)."""

    code: Literal["invalid_or_expired_token"] = "invalid_or_expired_token"
    message: str


class PasswordPolicyError(BaseModel):
    """``422`` body when the new password breaks the policy."""

    code: Literal["password_policy_failed"] = "password_policy_failed"
    message: str
    violations: list[PasswordViolationCode]
    policy: dict[str, object] = Field(default_factory=dict)


class AccountErrorBody(BaseModel):
    """The shared error envelope's ``error`` object (``docs/07`` "Error format")."""

    code: str
    message: str
    request_id: str | None = None
    details: dict[str, object] | None = None


class InvalidTokenErrorResponse(BaseModel):
    """The ``400`` response as served: the envelope, with the structured body in ``detail``."""

    error: AccountErrorBody
    detail: InvalidTokenError


class PasswordPolicyErrorResponse(BaseModel):
    """The ``422`` policy response as served: the envelope, with the body in ``detail``."""

    error: AccountErrorBody
    detail: PasswordPolicyError
