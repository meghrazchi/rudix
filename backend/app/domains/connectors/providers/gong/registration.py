"""Gong in the provider catalog: sign-in, scopes, and settings. No I/O."""

from __future__ import annotations

from app.domains.connectors.providers.gong.config import (
    DEFAULT_HISTORY_MONTHS,
    MAX_HISTORY_MONTHS,
)
from app.domains.connectors.schemas.connectors import (
    ProviderCapabilities,
    ProviderOAuthConfig,
    ProviderRateLimit,
    ProviderRegistration,
)
from app.models.enums import ConnectorAuthType, ConnectorCapability

# ``api:calls:read:media-url`` is left out on purpose: audio and video are never read.
SCOPES = (
    "api:calls:read:extensive",
    "api:calls:read:transcript",
    "api:permission-profile:read",
    "api:users:read",
    "api:workspaces:read",
)

REGISTRATION = ProviderRegistration(
    key="gong",
    display_name="Gong",
    reports_access=True,
    source_field="workspaces",
    app_console_url="https://app.gong.io/company/api",
    capabilities=ProviderCapabilities(
        auth_type=ConnectorAuthType.oauth2,
        capabilities=frozenset(
            {
                ConnectorCapability.acls,
                ConnectorCapability.deep_links,
                ConnectorCapability.deletions,
                ConnectorCapability.delta_sync,
                ConnectorCapability.rate_limits,
            }
        ),
        # Shared by everything that uses the API of the company, not only by Rudix.
        rate_limits=(
            ProviderRateLimit(name="company_second", max_requests=3, window_seconds=1),
            ProviderRateLimit(name="company_day", max_requests=10_000, window_seconds=86_400),
        ),
        max_page_size=100,
        notes=(
            "Reads the transcripts of the calls of one workspace. Audio and video are never "
            "read. People from outside of your company never get access."
        ),
    ),
    config_schema={
        "type": "object",
        "properties": {
            "workspaces": {
                "type": "array",
                "items": {"type": "string", "pattern": "^[0-9]{1,20}$"},
                "minItems": 1,
                "maxItems": 1,
                "title": "Workspace",
                "description": "The Gong workspace whose calls are read. One per connection.",
            },
            "history_months": {
                "type": "integer",
                "minimum": 1,
                "maximum": MAX_HISTORY_MONTHS,
                "default": DEFAULT_HISTORY_MONTHS,
                "title": "History (months)",
                "description": "Older calls are left out and removed.",
            },
        },
        "required": ["workspaces"],
        "additionalProperties": False,
    },
    oauth=ProviderOAuthConfig(
        authorization_endpoint="https://app.gong.io/oauth2/authorize",
        token_endpoint="https://app.gong.io/oauth2/generate-customer-token",
        token_endpoint_auth_method="client_secret_basic",
        default_scopes=SCOPES,
        required_scopes=SCOPES,
        refresh_sends_scope=False,
        # Every company has an API host of its own; ``config.api_base`` checks it before use.
        token_metadata_fields={"api_base_url": "api_base_url_for_customer"},
    ),
)
