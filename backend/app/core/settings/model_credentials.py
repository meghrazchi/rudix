"""Organization-aware provider resolution settings (1.1.0, R11-07).

With ``FEATURE_ENABLE_ORG_MODEL_CREDENTIALS`` off (the default) every model call uses the
platform key exactly as before. When it is on, a call made for an organization uses the
organization's own active key for the provider, else the platform key when
``PLATFORM_KEY_FALLBACK_ENABLED`` is on and the organization has not chosen "own keys only",
else it fails with a safe ``provider_not_configured`` error.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from pydantic import BaseModel, Field, field_validator

from app.core.settings.ai_providers import parse_model_catalog

if TYPE_CHECKING:
    from app.core.config import Settings

# Largest embedding output the vector store accepts.
_MAX_EMBEDDING_DIMENSION = 8192


class ModelCredentialsSettings(BaseModel):
    # Master switch for organization-aware resolution (F159 flag ``org_model_credentials``;
    # an organization override can turn it off for one organization).
    feature_enable_org_model_credentials: bool = False
    # D2: an organization without its own key for a provider uses the platform key.
    platform_key_fallback_enabled: bool = True
    # Per-process LRU of provider clients built from organization keys, keyed by
    # (organization, provider, credential version). Decrypted keys live only in the clients.
    provider_client_cache_max_size: int = Field(default=256, ge=1, le=100_000)
    provider_client_cache_ttl_seconds: int = Field(default=3600, ge=1, le=86_400)
    # R11-08: OpenAI embedding models an organization may choose (model_name:dimension). Gemini
    # models come from GEMINI_EMBEDDING_MODELS; Anthropic has no embeddings.
    openai_embedding_models: str = Field(
        default="text-embedding-3-small:1536,text-embedding-3-large:3072", max_length=4000
    )
    # After an organization's new embedding generation becomes active, the previous one stays
    # readable this long (processes still holding the old target), then its points are purged.
    # Must be at least VECTOR_INDEX_REGISTRY_CACHE_SECONDS, the per-process state cache TTL.
    org_embedding_retire_grace_seconds: int = Field(default=900, ge=0, le=7 * 86_400)
    # R11-09: host names an owner may give as a key's ``base_url`` (comma-separated, exact
    # match, https only). Empty: no custom base URL; the default provider hosts need none.
    model_provider_allowed_hosts: str = Field(default="", max_length=4000)
    # R11-09: the one minimal provider call that verifies a key (set, rotate, verify).
    model_credential_verify_timeout_seconds: float = Field(default=10.0, ge=1.0, le=30.0)
    # R11-09: key set and verify requests per organization per RATE_LIMIT_WINDOW_SECONDS.
    rate_limit_model_credential_requests: int = Field(default=10, ge=1, le=1000)

    @field_validator("model_provider_allowed_hosts")
    @classmethod
    def _validate_allowed_hosts(cls, value: str) -> str:
        for host in allowed_host_set(value):
            if "/" in host or ":" in host or "@" in host or " " in host:
                raise ValueError("MODEL_PROVIDER_ALLOWED_HOSTS takes host names only")
        return value

    @field_validator("openai_embedding_models")
    @classmethod
    def _validate_openai_embedding_models(cls, value: str) -> str:
        openai_embedding_dimensions(value)
        return value


def allowed_host_set(raw: str) -> frozenset[str]:
    """``MODEL_PROVIDER_ALLOWED_HOSTS`` as lower-case host names (trailing dots removed)."""
    return frozenset(host for part in raw.split(",") if (host := part.strip().rstrip(".").lower()))


def openai_embedding_dimensions(raw: str) -> dict[str, int]:
    """The OpenAI embedding catalogue setting as ``{model_name: dimension}``."""
    return dict(
        parse_model_catalog(raw, value_name="dimension", max_value=_MAX_EMBEDDING_DIMENSION)
    )


def validate_model_credentials(settings: Settings) -> None:
    """Reject a retire grace period shorter than the per-process index state cache (R11-08).

    A process can keep searching the previous generation (or the platform index) for up to
    ``VECTOR_INDEX_REGISTRY_CACHE_SECONDS`` after a switch; purging its points sooner would
    make those queries return not-found until the cache expires.
    """
    if settings.org_embedding_retire_grace_seconds < settings.vector_index_registry_cache_seconds:
        raise ValueError(
            "ORG_EMBEDDING_RETIRE_GRACE_SECONDS must be at least "
            "VECTOR_INDEX_REGISTRY_CACHE_SECONDS"
        )
