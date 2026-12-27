"""Linear provider metadata. No I/O and no adapter import."""

from __future__ import annotations

from app.domains.connectors.schemas.connectors import (
    ProviderCapabilities,
    ProviderExportFormat,
    ProviderOAuthConfig,
    ProviderRateLimit,
    ProviderRegistration,
)
from app.models.enums import ConnectorAuthType, ConnectorCapability

PROVIDER_KEY = "linear"
TEAM_ID_PATTERN = r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}"
MAX_TEAMS = 200

REGISTRATION = ProviderRegistration(
    key=PROVIDER_KEY,
    display_name="Linear",
    capabilities=ProviderCapabilities(
        auth_type=ConnectorAuthType.oauth2,
        capabilities=frozenset(
            {
                ConnectorCapability.acls,
                ConnectorCapability.comments,
                ConnectorCapability.deep_links,
                ConnectorCapability.deletions,
                ConnectorCapability.delta_sync,
                ConnectorCapability.rate_limits,
            }
        ),
        # Per signed-in user of the app; higher on larger Linear plans.
        rate_limits=(
            ProviderRateLimit(name="requests", max_requests=5_000, window_seconds=3_600),
            ProviderRateLimit(name="complexity", max_requests=2_000_000, window_seconds=3_600),
        ),
        export_formats=(ProviderExportFormat(format="text", mime_type="text/plain"),),
        max_page_size=250,
        notes=(
            "Indexes the issues, projects, and documents of the teams you choose. "
            "Only people who can open a team in Linear can read its content."
        ),
    ),
    reports_access=True,
    source_field="team_ids",
    app_console_url="https://linear.app/settings/api/applications/new",
    config_schema={
        "type": "object",
        "properties": {
            "team_ids": {
                "type": "array",
                "items": {"type": "string", "pattern": f"^{TEAM_ID_PATTERN}$"},
                "minItems": 1,
                "maxItems": MAX_TEAMS,
                "title": "Teams",
                "description": "Only the teams you choose are read, with their issues.",
            },
            "include_projects": {
                "type": "boolean",
                "default": True,
                "title": "Include projects",
                "description": "Projects of these teams with their updates.",
            },
            "include_documents": {
                "type": "boolean",
                "default": True,
                "title": "Include documents",
                "description": "Documents of these teams, their projects, and their issues.",
            },
            "include_archived": {
                "type": "boolean",
                "default": True,
                "title": "Include archived items",
                "description": "Linear archives closed issues by itself after some months.",
            },
        },
        "required": ["team_ids"],
        "additionalProperties": False,
    },
    oauth=ProviderOAuthConfig(
        authorization_endpoint="https://linear.app/oauth/authorize",
        token_endpoint="https://api.linear.app/oauth/token",
        revoke_endpoint="https://api.linear.app/oauth/revoke",
        use_pkce=True,
        scope_separator=",",
        # The documented fields of a refresh do not include the scope.
        refresh_sends_scope=False,
        default_scopes=("read",),
        required_scopes=("read",),
    ),
)
