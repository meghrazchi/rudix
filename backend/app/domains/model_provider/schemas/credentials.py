"""Organization model key API contracts (1.1.0, R11-09).

The API is write-only for the key: requests carry it as ``SecretStr`` and no response model
has a field that could hold it (``last4`` is the display hint). Validation messages never
include the value, and the validation error handler masks the echoed input of secret-named
fields (``app.core.errors.redact_validation_errors``).
"""

from __future__ import annotations

import string
from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator

CredentialProvider = Literal["openai", "anthropic", "gemini", "rerank"]
SetOutcome = Literal["set", "rotated", "unchanged"]
# Safe reasons a verification failed; never the provider's message.
VerificationReason = Literal[
    "invalid_key",
    "insufficient_quota",
    "network",
    "provider_error",
    "credential_unavailable",
    "base_url_not_allowed",
]
_KEY_CHARACTERS = frozenset(string.ascii_letters + string.digits + "-_.~+/=:")
_KEY_PLACEHOLDER = "<the provider API key>"


class ModelCredentialSetRequest(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        json_schema_extra={"examples": [{"api_key": _KEY_PLACEHOLDER, "label": "Production"}]},
    )

    api_key: SecretStr = Field(min_length=8, max_length=512)
    label: str = Field(min_length=1, max_length=80)
    # Only hosts on MODEL_PROVIDER_ALLOWED_HOSTS, https; omit for the provider's default host.
    base_url: str | None = Field(default=None, max_length=512)

    @field_validator("api_key")
    @classmethod
    def _key_is_one_token(cls, value: SecretStr) -> SecretStr:
        cleaned = value.get_secret_value().strip()
        if len(cleaned) < 8 or not set(cleaned) <= _KEY_CHARACTERS:
            raise ValueError("api_key must be a single API key without spaces")
        return SecretStr(cleaned)

    @field_validator("label")
    @classmethod
    def _label_not_blank(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("label must not be blank")
        return cleaned

    @field_validator("base_url")
    @classmethod
    def _blank_base_url_is_none(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return value.strip() or None


class ModelCredentialSummary(BaseModel):
    provider: CredentialProvider
    label: str
    last4: str
    status: Literal["active", "invalid"]
    base_url: str | None
    last_verified_at: datetime | None
    last_used_at: datetime | None
    last_error_code: str | None
    version: int
    created_at: datetime
    updated_at: datetime


class ModelCredentialListResponse(BaseModel):
    items: list[ModelCredentialSummary]
    own_keys_only: bool
    platform_key_fallback_enabled: bool


class ModelCredentialSetResponse(BaseModel):
    outcome: SetOutcome
    credential: ModelCredentialSummary


class ModelCredentialVerifyResponse(BaseModel):
    verified: bool
    reason: VerificationReason | None = None
    credential: ModelCredentialSummary


class ModelCredentialEventItem(BaseModel):
    id: UUID
    provider: CredentialProvider
    event_type: str
    version: int
    # First characters of the HMAC fingerprint: tells keys apart, reveals nothing.
    fingerprint_prefix: str | None
    actor_user_id: UUID | None
    error_code: str | None
    created_at: datetime


class ModelCredentialEventsResponse(BaseModel):
    items: list[ModelCredentialEventItem]
    limit: int
    offset: int
    has_more: bool


class ModelCredentialPolicyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    own_keys_only: bool


class ModelCredentialPolicyResponse(BaseModel):
    own_keys_only: bool
    platform_key_fallback_enabled: bool


class ModelCredentialErrorResponse(BaseModel):
    """Error body (under ``detail``) of the key API."""

    code: str
    message: str
    reason: VerificationReason | None = None
