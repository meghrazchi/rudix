"""Organization-aware provider resolution settings (1.1.0, R11-07).

With ``FEATURE_ENABLE_ORG_MODEL_CREDENTIALS`` off (the default) every model call uses the
platform key exactly as before. When it is on, a call made for an organization uses the
organization's own active key for the provider, else the platform key when
``PLATFORM_KEY_FALLBACK_ENABLED`` is on and the organization has not chosen "own keys only",
else it fails with a safe ``provider_not_configured`` error.
"""

from __future__ import annotations

from pydantic import BaseModel, Field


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
