"""Smartsheet provider metadata. No I/O and no adapter import."""

from __future__ import annotations

from app.domains.connectors.providers.smartsheet.config import (
    DEFAULT_MAX_MB,
    MAX_MB,
    MAX_SOURCES,
    REGIONS,
    SOURCE_PATTERN,
)
from app.domains.connectors.schemas.connectors import (
    ProviderCapabilities,
    ProviderOAuthConfig,
    ProviderRateLimit,
    ProviderRegistration,
)
from app.models.enums import ConnectorAuthType, ConnectorCapability

PROVIDER_KEY = "smartsheet"

_SCOPES = ("READ_SHEETS", "READ_USERS")

REGISTRATION = ProviderRegistration(
    key=PROVIDER_KEY,
    display_name="Smartsheet",
    capabilities=ProviderCapabilities(
        auth_type=ConnectorAuthType.oauth2,
        capabilities=frozenset(
            {
                ConnectorCapability.acls,
                ConnectorCapability.attachments,
                ConnectorCapability.comments,
                ConnectorCapability.deep_links,
                ConnectorCapability.deletions,
                ConnectorCapability.delta_sync,
                ConnectorCapability.files,
                ConnectorCapability.rate_limits,
            }
        ),
        rate_limits=(
            ProviderRateLimit(name="calls_per_minute", max_requests=300, window_seconds=60),
        ),
        max_page_size=1000,
        notes=(
            "Reads the rows, discussions, and attached files of the chosen sheets and "
            "workspaces. Only people a sheet or its workspace is shared with find its content."
        ),
    ),
    config_schema={
        "type": "object",
        "properties": {
            "sources": {
                "type": "array",
                "items": {"type": "string", "pattern": SOURCE_PATTERN},
                "maxItems": MAX_SOURCES,
                "title": "Sheets and workspaces",
                "description": "The Smartsheet sheets and workspaces to sync.",
            },
            "region": {
                "type": "string",
                "enum": list(REGIONS),
                "default": "com",
                "title": "Data region",
                "description": (
                    "The end of the address you sign in to: com for app.smartsheet.com, "
                    "eu for app.smartsheet.eu, au for app.smartsheet.au."
                ),
            },
            "include_discussions": {
                "type": "boolean",
                "default": True,
                "title": "Include discussions (comments)",
            },
            "include_attachments": {
                "type": "boolean",
                "default": True,
                "title": "Include attached files",
            },
            "max_file_size_mb": {
                "type": "integer",
                "minimum": 1,
                "maximum": MAX_MB,
                "default": DEFAULT_MAX_MB,
                "title": "Largest file size (MB)",
                "description": "Larger files are left out.",
            },
        },
        "required": ["sources"],
        "additionalProperties": False,
    },
    source_field="sources",
    reports_access=True,
    app_console_url="https://developers.smartsheet.com/register",
    oauth=ProviderOAuthConfig(
        authorization_endpoint="https://app.smartsheet.{region}/b/authorize",
        token_endpoint="https://api.smartsheet.{region}/2.0/token",
        revoke_endpoint="https://api.smartsheet.{region}/2.0/token",
        revoke_style="bearer_delete",
        endpoint_params={"region": "|".join(REGIONS)},
        default_scopes=_SCOPES,
        required_scopes=_SCOPES,
        refresh_sends_scope=False,
    ),
)
