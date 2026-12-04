"""Password re-authentication (1.1.0, R11-09)."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, SecretStr


class ReauthRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # SecretStr: a validation error never echoes the password.
    password: SecretStr = Field(min_length=1, max_length=1024)


class ReauthResponse(BaseModel):
    reauth_token: str
    expires_in: int


class ReauthErrorResponse(BaseModel):
    """Error body (under ``detail``) of re-authentication refusals."""

    code: Literal[
        "invalid_password",
        "account_locked",
        "reauth_unavailable",
        "reauth_required",
    ]
    message: str
