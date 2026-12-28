"""Provider metadata of the GitLab connector (no I/O, no adapter import)."""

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
    key="gitlab",
    display_name="GitLab",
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
        # The Free plan, per signed-in user; other plans allow more.
        rate_limits=(
            ProviderRateLimit(name="rest_api_hour", max_requests=5_000, window_seconds=3_600),
            ProviderRateLimit(name="rest_api_minute", max_requests=100, window_seconds=60),
        ),
        export_formats=(ProviderExportFormat(format="text", mime_type="text/plain"),),
        max_page_size=100,
        notes=(
            "Reads gitlab.com with the read-only scope read_api. Only the chosen projects are "
            "synced. Internal notes are never read into a document."
        ),
    ),
    reports_access=True,
    source_field="projects",
    app_console_url="https://gitlab.com/-/user_settings/applications",
    config_schema={
        "type": "object",
        "properties": {
            "projects": {
                "type": "array",
                "items": {"type": "string", "pattern": r"^[1-9][0-9]{0,17}$"},
                "minItems": 1,
                "maxItems": 500,
                "title": "Projects",
                "description": "Only the projects you choose are read.",
            },
            "include_files": {
                "type": "boolean",
                "default": True,
                "title": "Documentation files",
                "description": "Read README, Markdown, and text files of the default branch.",
            },
            "include_issues": {
                "type": "boolean",
                "default": True,
                "title": "Issues",
                "description": "Read issues with their comments.",
            },
            "include_merge_requests": {
                "type": "boolean",
                "default": True,
                "title": "Merge requests",
                "description": "Read merge requests with their comments.",
            },
            "include_wiki": {
                "type": "boolean",
                "default": True,
                "title": "Wiki pages",
                "description": "Read the wiki of each project.",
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
                "description": "For issues and merge requests, by their last change.",
            },
        },
        "additionalProperties": False,
    },
    # Fixed to gitlab.com. The shared sign-in sends the operator's client secret to the token
    # address without the outbound address check, so a host typed by a customer is not offered.
    account_link=ProviderAccountLink(scopes=("read_user",)),
    oauth=ProviderOAuthConfig(
        authorization_endpoint="https://gitlab.com/oauth/authorize",
        token_endpoint="https://gitlab.com/oauth/token",
        revoke_endpoint="https://gitlab.com/oauth/revoke",
        use_pkce=True,
        refresh_sends_scope=False,
        default_scopes=("read_api",),
        required_scopes=("read_api",),
    ),
)
