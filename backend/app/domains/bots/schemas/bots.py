from __future__ import annotations

from datetime import date, datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    ValidationError,
    field_validator,
    model_validator,
)

from app.domains.chat.schemas.chat import SourceScopeRequest

BotProvider = Literal["slack", "teams"]
BotInstallationStatus = Literal["enabled", "disabled"]
BotUserMappingStatus = Literal["active", "disabled"]


def _strip_required(value: str) -> str:
    trimmed = value.strip()
    if not trimmed:
        raise ValueError("value must not be blank")
    return trimmed


def _ensure_safe_config(value: dict[str, Any] | None) -> dict[str, Any] | None:
    if value is None:
        return None
    blocked_keys = _secret_like_config_keys(value)
    if blocked_keys:
        raise ValueError(
            "config must not contain secrets; use the credential endpoint for bot tokens"
        )
    return _normalize_typed_config(value)


def _normalize_typed_config(value: dict[str, Any]) -> dict[str, Any]:
    """Validate the typed keys (v090-C1) and keep every other free-form key as it was."""
    typed = {key: value[key] for key in BOT_TYPED_CONFIG_KEYS if key in value}
    if not typed:
        return value
    try:
        parsed = BotInstallationConfig.model_validate(typed)
    except ValidationError as exc:
        errors = exc.errors()
        location = ".".join(str(part) for part in errors[0]["loc"]) if errors else ""
        message = errors[0]["msg"] if errors else "invalid"
        raise ValueError(f"invalid bot config {location}: {message}") from exc
    normalized = parsed.model_dump(mode="json")
    return {**value, **{key: normalized[key] for key in typed}}


def _secret_like_config_keys(value: object, *, prefix: str = "") -> list[str]:
    blocked_fragments = ("token", "secret", "password", "credential", "authorization")
    if isinstance(value, dict):
        blocked: list[str] = []
        for key, nested_value in value.items():
            key_text = str(key)
            path = f"{prefix}.{key_text}" if prefix else key_text
            if any(fragment in key_text.lower() for fragment in blocked_fragments):
                blocked.append(path)
            blocked.extend(_secret_like_config_keys(nested_value, prefix=path))
        return sorted(blocked)
    if isinstance(value, list):
        blocked = []
        for index, item in enumerate(value):
            path = f"{prefix}[{index}]"
            blocked.extend(_secret_like_config_keys(item, prefix=path))
        return sorted(blocked)
    return []


class BotInstallationCreateRequest(BaseModel):
    provider: BotProvider
    external_workspace_id: str = Field(min_length=1, max_length=255)
    external_tenant_id: str | None = Field(default=None, max_length=255)
    external_team_id: str | None = Field(default=None, max_length=255)
    display_name: str | None = Field(default=None, max_length=255)
    status: BotInstallationStatus = "enabled"
    default_source_scope: SourceScopeRequest | None = None
    config: dict[str, Any] = Field(default_factory=dict)

    @field_validator("external_workspace_id")
    @classmethod
    def validate_workspace_id(cls, value: str) -> str:
        return _strip_required(value)

    @field_validator("external_tenant_id", "external_team_id", "display_name")
    @classmethod
    def validate_optional_text(cls, value: str | None) -> str | None:
        if value is None:
            return None
        trimmed = value.strip()
        return trimmed or None

    @field_validator("config")
    @classmethod
    def validate_config(cls, value: dict[str, Any]) -> dict[str, Any]:
        return _ensure_safe_config(value) or {}


class BotInstallationUpdateRequest(BaseModel):
    display_name: str | None = Field(default=None, max_length=255)
    status: BotInstallationStatus | None = None
    default_source_scope: SourceScopeRequest | None = None
    config: dict[str, Any] | None = None

    @field_validator("display_name")
    @classmethod
    def validate_display_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        trimmed = value.strip()
        return trimmed or None

    @field_validator("config")
    @classmethod
    def validate_config(cls, value: dict[str, Any] | None) -> dict[str, Any] | None:
        return _ensure_safe_config(value)


class BotUserMappingUpsertRequest(BaseModel):
    external_user_id: str = Field(min_length=1, max_length=255)
    rudix_user_id: str = Field(min_length=1, max_length=64)
    external_email: str | None = Field(default=None, max_length=255)
    status: BotUserMappingStatus = "active"

    @field_validator("external_user_id", "rudix_user_id")
    @classmethod
    def validate_required_text(cls, value: str) -> str:
        return _strip_required(value)

    @field_validator("external_email")
    @classmethod
    def validate_email(cls, value: str | None) -> str | None:
        if value is None:
            return None
        trimmed = value.strip().lower()
        return trimmed or None


class BotCredentialUpdateRequest(BaseModel):
    bot_token: SecretStr
    scopes: list[str] = Field(default_factory=list, max_length=50)
    expires_at: datetime | None = None

    @field_validator("bot_token")
    @classmethod
    def validate_bot_token(cls, value: SecretStr) -> SecretStr:
        if not value.get_secret_value().strip():
            raise ValueError("bot_token must not be blank")
        return value

    @field_validator("scopes")
    @classmethod
    def validate_scopes(cls, value: list[str]) -> list[str]:
        normalized: list[str] = []
        for item in value:
            cleaned = str(item).strip()
            if not cleaned:
                continue
            if cleaned not in normalized:
                normalized.append(cleaned)
        return normalized


class BotCredentialResponse(BaseModel):
    configured: bool
    fingerprint: str | None = None
    encryption_key_id: str | None = None
    encryption_algorithm: str | None = None
    scopes: list[str] = Field(default_factory=list)
    expires_at: datetime | None = None


class BotSlackOAuthStartRequest(BaseModel):
    scopes: list[str] | None = Field(default=None, max_length=50)
    redirect_uri: str | None = Field(default=None, max_length=2048)

    @field_validator("scopes")
    @classmethod
    def validate_scopes(cls, value: list[str] | None) -> list[str] | None:
        if value is None:
            return None
        normalized: list[str] = []
        for item in value:
            cleaned = str(item).strip()
            if not cleaned:
                continue
            if cleaned not in normalized:
                normalized.append(cleaned)
        return normalized

    @field_validator("redirect_uri")
    @classmethod
    def validate_redirect_uri(cls, value: str | None) -> str | None:
        if value is None:
            return None
        trimmed = value.strip()
        return trimmed or None


class BotSlackOAuthStartResponse(BaseModel):
    authorization_url: str
    state: str
    redirect_uri: str
    scopes: list[str]
    expires_in_seconds: int


class BotInstallationResponse(BaseModel):
    id: str
    organization_id: str
    provider: BotProvider
    external_workspace_id: str
    external_tenant_id: str | None = None
    external_team_id: str | None = None
    display_name: str | None = None
    status: BotInstallationStatus
    default_source_scope: SourceScopeRequest | None = None
    config: dict[str, Any] = Field(default_factory=dict)
    credential: BotCredentialResponse = Field(
        default_factory=lambda: BotCredentialResponse(configured=False)
    )
    created_at: datetime
    updated_at: datetime


class BotSlackOAuthCallbackResponse(BaseModel):
    ok: bool
    installation: BotInstallationResponse
    credential: BotCredentialResponse


class BotInstallationListResponse(BaseModel):
    items: list[BotInstallationResponse]
    total: int


class BotUserMappingResponse(BaseModel):
    id: str
    installation_id: str
    organization_id: str
    rudix_user_id: str
    external_user_id: str
    external_email: str | None = None
    status: BotUserMappingStatus
    created_at: datetime
    updated_at: datetime


class BotUserMappingListResponse(BaseModel):
    items: list[BotUserMappingResponse]
    total: int


# v090-C1: typed channel scopes and allowed scope modes, stored inside ``config_json``.
BotScopeMode = Literal["all", "collection", "documents", "none"]
BOT_SCOPE_MODES: tuple[BotScopeMode, ...] = ("all", "collection", "documents", "none")
BOT_TYPED_CONFIG_KEYS: tuple[str, ...] = (
    "channel_scopes",
    "allowed_scope_modes",
    "require_channel_mapping",
)
_MAX_CHANNEL_SCOPES = 500


def _unique_uuid_strings(values: list[UUID]) -> list[UUID]:
    unique: list[UUID] = []
    for value in values:
        if value not in unique:
            unique.append(value)
    return unique


class BotChannelScope(BaseModel):
    model_config = ConfigDict(extra="forbid")

    channel_id: str = Field(min_length=1, max_length=255)
    collection_ids: list[UUID] = Field(default_factory=list, max_length=50)
    document_ids: list[UUID] = Field(default_factory=list, max_length=200)
    label: str | None = Field(default=None, max_length=255)
    # 1.9.0 (R19-01): the data scope (for example a customer) this channel belongs to.
    scope_label_id: UUID | None = None

    @field_validator("channel_id")
    @classmethod
    def validate_channel_id(cls, value: str) -> str:
        return _strip_required(value)

    @field_validator("label")
    @classmethod
    def validate_label(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return value.strip() or None

    @field_validator("collection_ids", "document_ids")
    @classmethod
    def dedupe_ids(cls, value: list[UUID]) -> list[UUID]:
        return _unique_uuid_strings(value)

    @model_validator(mode="after")
    def require_target(self) -> BotChannelScope:
        if not self.collection_ids and not self.document_ids:
            raise ValueError("a channel scope needs at least one collection or document")
        return self


class BotInstallationConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    channel_scopes: list[BotChannelScope] = Field(
        default_factory=list, max_length=_MAX_CHANNEL_SCOPES
    )
    allowed_scope_modes: list[BotScopeMode] = Field(
        default_factory=lambda: list(BOT_SCOPE_MODES), min_length=1, max_length=4
    )
    require_channel_mapping: bool = False

    @field_validator("allowed_scope_modes")
    @classmethod
    def dedupe_modes(cls, value: list[BotScopeMode]) -> list[BotScopeMode]:
        return [mode for mode in BOT_SCOPE_MODES if mode in value]

    @model_validator(mode="after")
    def unique_channels(self) -> BotInstallationConfig:
        seen: set[str] = set()
        for scope in self.channel_scopes:
            if scope.channel_id in seen:
                raise ValueError(f"duplicate channel_id: {scope.channel_id}")
            seen.add(scope.channel_id)
        return self

    def scope_for_channel(self, channel_id: str | None) -> BotChannelScope | None:
        if not channel_id:
            return None
        for scope in self.channel_scopes:
            if scope.channel_id == channel_id:
                return scope
        return None


class BotChannelScopesResponse(BaseModel):
    installation_id: str
    config: BotInstallationConfig


class BotUsageDay(BaseModel):
    day: date
    outcomes: dict[str, int] = Field(default_factory=dict)
    total: int = 0


class BotUsageResponse(BaseModel):
    installation_id: str
    days: int
    since: datetime
    totals: dict[str, int] = Field(default_factory=dict)
    total_requests: int = 0
    distinct_users: int = 0
    last_activity_at: datetime | None = None
    daily: list[BotUsageDay] = Field(default_factory=list)


class BotCitationLinkResponse(BaseModel):
    label: str
    document_id: str
    chunk_id: str
    filename: str | None = None
    page_number: int | None = None
    url: str


class BotErrorResponse(BaseModel):
    code: str
    message: str


class BotAskResponse(BaseModel):
    ok: bool
    provider: BotProvider
    response_type: Literal["in_channel", "ephemeral"] = "ephemeral"
    text: str
    loading_text: str | None = None
    thread_id: str | None = None
    chat_session_id: str | None = None
    message_id: str | None = None
    not_found: bool = False
    citations: list[BotCitationLinkResponse] = Field(default_factory=list)
    error: BotErrorResponse | None = None
