"""Provider metadata of the GitHub connector (no I/O, no adapter import)."""

from __future__ import annotations

from app.domains.connectors.schemas.connectors import (
    ProviderCapabilities,
    ProviderExportFormat,
    ProviderOAuthConfig,
    ProviderRateLimit,
    ProviderRegistration,
)
from app.models.enums import ConnectorAuthType, ConnectorCapability

REGISTRATION = ProviderRegistration(
    key="github",
    display_name="GitHub",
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
        # Per signed-in user, shared with that person's other GitHub tools.
        rate_limits=(ProviderRateLimit(name="rest_api", max_requests=5_000, window_seconds=3_600),),
        export_formats=(ProviderExportFormat(format="text", mime_type="text/plain"),),
        max_page_size=100,
        notes=(
            "Uses a GitHub App of your organization with read-only access to metadata, "
            "contents, issues, and pull requests. Only the listed repositories are synced."
        ),
    ),
    config_schema={
        "type": "object",
        "properties": {
            "repositories": {
                "type": "array",
                "items": {"type": "string"},
                "minItems": 1,
                "title": "Repositories",
                "description": (
                    "Repositories to sync, each as owner/name. Nothing is synced without one."
                ),
            },
            "include_issues": {
                "type": "boolean",
                "default": True,
                "title": "Include issues",
                "description": "Sync issues with their description and comments.",
            },
            "include_pull_requests": {
                "type": "boolean",
                "default": True,
                "title": "Include pull requests",
                "description": "Sync pull requests with description, comments, and reviews.",
            },
            "include_source_code": {
                "type": "boolean",
                "default": False,
                "title": "Include source code",
                "description": "Also sync source files, not only Markdown and text files.",
            },
            "history_months": {
                "type": "integer",
                "minimum": 1,
                "maximum": 120,
                "default": 12,
                "title": "History (months)",
                "description": (
                    "Issues and pull requests updated in this period are synced. "
                    "Files are always synced in their current version."
                ),
            },
        },
        "required": ["repositories"],
        "additionalProperties": False,
    },
    oauth=ProviderOAuthConfig(
        authorization_endpoint="https://github.com/login/oauth/authorize",
        token_endpoint="https://github.com/login/oauth/access_token",
        # GitHub removes a token through DELETE /applications/{client_id}/token, not through
        # an RFC 7009 endpoint.
        revoke_endpoint=None,
        # A GitHub App has no permission scopes; its registration decides what it may read.
        # ``offline_access`` only asks for an expiring token with a refresh token.
        default_scopes=("offline_access",),
        optional_scopes=("offline_access",),
    ),
)
