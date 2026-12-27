"""Asana provider metadata. No I/O and no adapter import."""

from __future__ import annotations

from app.domains.connectors.schemas.connectors import (
    ProviderCapabilities,
    ProviderOAuthConfig,
    ProviderRateLimit,
    ProviderRegistration,
)
from app.models.enums import ConnectorAuthType, ConnectorCapability

# Read-only. Asana has no such scope for memberships, status updates, and project briefs: they
# need "Full permissions", which can also write, so they are not used.
_SCOPES = (
    "attachments:read",
    "custom_fields:read",
    "projects:read",
    "stories:read",
    "tasks:read",
    "team_memberships:read",
    "teams:read",
    "users:read",
    "workspaces:read",
)

REGISTRATION = ProviderRegistration(
    key="asana",
    display_name="Asana",
    capabilities=ProviderCapabilities(
        auth_type=ConnectorAuthType.oauth2,
        capabilities=frozenset(
            {
                ConnectorCapability.acls,
                ConnectorCapability.comments,
                ConnectorCapability.deep_links,
                ConnectorCapability.deletions,
                ConnectorCapability.delta_sync,
                ConnectorCapability.files,
                ConnectorCapability.rate_limits,
            }
        ),
        # Free workspaces; paid ones have 1,500. The adapter obeys the answers, not this number.
        rate_limits=(ProviderRateLimit(name="requests", max_requests=150, window_seconds=60),),
        max_page_size=100,
        notes=(
            "Reads the chosen projects with their tasks, comments, and files. "
            "Private projects are readable only by their members."
        ),
    ),
    source_field="projects",
    reports_access=True,
    app_console_url="https://app.asana.com/0/my-apps",
    config_schema={
        "type": "object",
        "properties": {
            "projects": {
                "type": "array",
                "items": {"type": "string", "pattern": "^[0-9]{1,20}$"},
                "minItems": 1,
                "maxItems": 500,
                "title": "Projects",
                "description": "Only the projects you choose are read.",
            },
            "include_attachments": {
                "type": "boolean",
                "default": True,
                "title": "Files",
                "description": "Read files that were uploaded to tasks and projects.",
            },
        },
        "required": ["projects"],
        "additionalProperties": False,
    },
    oauth=ProviderOAuthConfig(
        authorization_endpoint="https://app.asana.com/-/oauth_authorize",
        token_endpoint="https://app.asana.com/-/oauth_token",
        revoke_endpoint="https://app.asana.com/-/oauth_revoke",
        default_scopes=_SCOPES,
        required_scopes=_SCOPES,
        use_pkce=True,
        refresh_sends_scope=False,
        account_id_field="data.gid",
    ),
)
