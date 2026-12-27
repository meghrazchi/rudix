"""Productboard provider metadata. No I/O and no adapter import."""

from __future__ import annotations

from app.domains.connectors.schemas.connectors import (
    ProviderCapabilities,
    ProviderExportFormat,
    ProviderOAuthConfig,
    ProviderRateLimit,
    ProviderRegistration,
)
from app.models.enums import ConnectorAuthType, ConnectorCapability

PROVIDER_KEY = "productboard"

REGISTRATION = ProviderRegistration(
    key=PROVIDER_KEY,
    display_name="Productboard",
    capabilities=ProviderCapabilities(
        auth_type=ConnectorAuthType.oauth2,
        capabilities=frozenset(
            {
                ConnectorCapability.deep_links,
                ConnectorCapability.deletions,
                ConnectorCapability.delta_sync,
                ConnectorCapability.rate_limits,
            }
        ),
        rate_limits=(ProviderRateLimit(name="requests", max_requests=50, window_seconds=1),),
        export_formats=(ProviderExportFormat(format="text", mime_type="text/plain"),),
        notes=(
            "Indexes products, components, features, objectives, initiatives, and releases. "
            "They stay closed, because Productboard does not say who may see them. Before you "
            "open this connection to all members: that also opens products limited to certain "
            "teamspaces, since the administrator who signs in sees all of them."
        ),
    ),
    reports_access=True,
    app_console_url="https://app.productboard.com/oauth2/applications",
    config_schema={
        "type": "object",
        "properties": {
            "include_notes": {
                "type": "boolean",
                "default": False,
                "title": "Include customer feedback notes",
                "description": "Notes often hold personal data of customers.",
            },
            "include_planning": {
                "type": "boolean",
                "default": True,
                "title": "Include objectives, initiatives, and releases",
                "description": "Also key results and release groups.",
            },
            "include_archived": {
                "type": "boolean",
                "default": False,
                "title": "Include archived items",
                "description": "Items that were archived in Productboard.",
            },
        },
        "additionalProperties": False,
    },
    oauth=ProviderOAuthConfig(
        authorization_endpoint="https://app.productboard.com/oauth2/authorize",
        token_endpoint="https://app.productboard.com/oauth2/token",
        revoke_endpoint="https://app.productboard.com/oauth2/revoke",
        use_pkce=True,
        refresh_sends_scope=False,
        default_scopes=("entities:read", "notes:read"),
        required_scopes=("entities:read",),
        optional_scopes=("notes:read",),
    ),
)
