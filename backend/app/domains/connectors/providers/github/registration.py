"""Provider metadata of the GitHub connector (no I/O, no adapter import)."""

from __future__ import annotations

from app.domains.connectors.schemas.account_link import ProviderAccountLink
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
    source_field="repositories",
    app_console_url="https://github.com/settings/apps/new",
    config_schema={
        "type": "object",
        "properties": {
            "repositories": {
                "type": "array",
                "items": {
                    "type": "string",
                    "pattern": r"^[A-Za-z0-9][A-Za-z0-9_-]*/[A-Za-z0-9._-]+$",
                },
                "minItems": 1,
                "maxItems": 500,
                "title": "Repositories",
                "description": "Only the repositories you choose are read.",
            },
            "include_issues": {
                "type": "boolean",
                "default": True,
                "title": "Issues",
                "description": "Read issues with their comments.",
            },
            "include_pull_requests": {
                "type": "boolean",
                "default": True,
                "title": "Pull requests",
                "description": "Read pull requests with their comments and reviews.",
            },
            "include_source_code": {
                "type": "boolean",
                "default": False,
                "title": "Source code",
                "description": "Read program files too, not only Markdown and text files.",
            },
            "history_months": {
                "type": "integer",
                "minimum": 1,
                "maximum": 120,
                "default": 12,
                "title": "How many months back",
                "description": "For issues and pull requests, by their last change.",
            },
        },
        "additionalProperties": False,
    },
    account_link=ProviderAccountLink(
        # A GitHub App needs no scope to name the person who signs in.
        authorization_params={"prompt": "select_account"}
    ),
    oauth=ProviderOAuthConfig(
        authorization_endpoint="https://github.com/login/oauth/authorize",
        token_endpoint="https://github.com/login/oauth/access_token",
        revoke_endpoint="https://api.github.com/applications/{client_id}/token",
        revoke_style="client_delete",
        use_pkce=True,
        # A GitHub App has no permission scopes; its registration decides what it may read.
        # ``offline_access`` only asks for an expiring token with a refresh token.
        default_scopes=("offline_access",),
        optional_scopes=("offline_access",),
    ),
)
