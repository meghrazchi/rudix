"""What Rudix knows about Pipedrive before a connection exists. No I/O."""

from __future__ import annotations

from app.domains.connectors.schemas.connectors import (
    ProviderCapabilities,
    ProviderExportFormat,
    ProviderOAuthConfig,
    ProviderRateLimit,
    ProviderRegistration,
)
from app.models.enums import ConnectorAuthType, ConnectorCapability

OBJECT_TYPES = ("deals", "organizations", "leads")
# Pipedrive sets these on the app; they are named here so that a token with more is refused.
SCOPES = ("base", "deals:read", "contacts:read", "leads:read", "users:read")

REGISTRATION = ProviderRegistration(
    key="pipedrive",
    display_name="Pipedrive",
    app_console_url="https://app.pipedrive.com/developer-hub",
    reports_access=True,
    capabilities=ProviderCapabilities(
        auth_type=ConnectorAuthType.oauth2,
        capabilities=frozenset(
            {
                ConnectorCapability.acls,
                ConnectorCapability.comments,
                ConnectorCapability.files,
                ConnectorCapability.deep_links,
                ConnectorCapability.deletions,
                ConnectorCapability.delta_sync,
                ConnectorCapability.rate_limits,
            }
        ),
        # The lowest burst limit of an OAuth app; a daily token budget applies on top.
        rate_limits=(ProviderRateLimit(name="oauth_burst", max_requests=80, window_seconds=2),),
        export_formats=(ProviderExportFormat(format="text", mime_type="text/plain"),),
        max_page_size=100,
        notes=(
            "Reads deals, organizations, and leads with their notes and files. Sign in as a "
            "Pipedrive administrator. No mail is read."
        ),
    ),
    config_schema={
        "type": "object",
        "properties": {
            "objects": {
                "type": "array",
                "items": {"type": "string", "enum": list(OBJECT_TYPES)},
                "default": list(OBJECT_TYPES),
                "title": "What to sync",
                "description": "Deals, organizations, and leads.",
            },
            "include_notes": {
                "type": "boolean",
                "default": True,
                "title": "Include notes",
                "description": "Add the notes written on each record.",
            },
            "include_files": {
                "type": "boolean",
                "default": True,
                "title": "Include files",
                "description": "PDF, Word, text, and CSV files attached to the records.",
            },
        },
        "additionalProperties": False,
    },
    oauth=ProviderOAuthConfig(
        authorization_endpoint="https://oauth.pipedrive.com/oauth/authorize",
        token_endpoint="https://oauth.pipedrive.com/oauth/token",
        token_endpoint_auth_method="client_secret_basic",
        revoke_endpoint="https://oauth.pipedrive.com/oauth/revoke",
        revoke_style="client_form",
        default_scopes=SCOPES,
        required_scopes=SCOPES,
        # The token answer may separate scopes with commas.
        scope_separator=",",
        refresh_sends_scope=False,
        # The company's own API address. A new company ends links and stored readers.
        token_metadata_fields={"api_domain": "api_domain"},
        account_id_field="api_domain",
    ),
)
