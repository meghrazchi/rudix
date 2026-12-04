"""Organization Langfuse project API contracts (1.1.0, R11-10).

Write-only for the keys: both arrive as ``SecretStr`` and no response field can hold them
(``public_key_last4`` is the display hint). The responses also show the effective redaction,
sample rate, and capture switch, after the platform floor is applied.
"""

from __future__ import annotations

import string
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator

RedactionMode = Literal["none", "inputs", "all"]
_KEY_CHARACTERS = frozenset(string.ascii_letters + string.digits + "-_.~+/=:")


def _one_token(value: SecretStr, name: str) -> SecretStr:
    cleaned = value.get_secret_value().strip()
    if len(cleaned) < 8 or not set(cleaned) <= _KEY_CHARACTERS:
        raise ValueError(f"{name} must be a single Langfuse key without spaces")
    return SecretStr(cleaned)


class ObservabilitySettingsRequest(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        json_schema_extra={
            "examples": [
                {
                    "host": "https://langfuse.example.com",
                    "public_key": "<the Langfuse public key>",
                    "secret_key": "<the Langfuse secret key>",
                    "redaction_mode": "inputs",
                    "sample_rate": 1.0,
                    "capture_input_output": True,
                }
            ]
        },
    )

    # https only, a host on LANGFUSE_ORG_ALLOWED_HOSTS, resolving to public addresses.
    host: str = Field(min_length=8, max_length=512)
    public_key: SecretStr = Field(min_length=8, max_length=256)
    secret_key: SecretStr = Field(min_length=8, max_length=256)
    redaction_mode: RedactionMode = "none"
    sample_rate: float = Field(default=1.0, ge=0.0, le=1.0)
    capture_input_output: bool = True

    @field_validator("host")
    @classmethod
    def _strip_host(cls, value: str) -> str:
        return value.strip()

    @field_validator("public_key")
    @classmethod
    def _public_key_is_one_token(cls, value: SecretStr) -> SecretStr:
        return _one_token(value, "public_key")

    @field_validator("secret_key")
    @classmethod
    def _secret_key_is_one_token(cls, value: SecretStr) -> SecretStr:
        return _one_token(value, "secret_key")


class ObservabilityEffectiveSettings(BaseModel):
    redaction_mode: RedactionMode
    sample_rate: float
    capture_input_output: bool


class ObservabilitySettingsResponse(BaseModel):
    """``configured`` is False (and the other fields empty) when no project is set."""

    enabled: bool
    configured: bool
    host: str | None = None
    public_key_last4: str | None = None
    redaction_mode: RedactionMode | None = None
    sample_rate: float | None = None
    capture_input_output: bool | None = None
    version: int | None = None
    updated_at: datetime | None = None
    # The platform floor applied: what the organization's project actually receives.
    effective: ObservabilityEffectiveSettings | None = None
