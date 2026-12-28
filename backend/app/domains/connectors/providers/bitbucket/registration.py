"""Provider metadata of the Bitbucket Cloud connector (no I/O, no adapter import)."""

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

_UUID = r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}"

REGISTRATION = ProviderRegistration(
    key="bitbucket",
    display_name="Bitbucket",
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
        # Repository data, per signed-in user, shared with that person's other tools.
        rate_limits=(ProviderRateLimit(name="rest_api", max_requests=1_000, window_seconds=3_600),),
        export_formats=(ProviderExportFormat(format="text", mime_type="text/plain"),),
        max_page_size=100,
        notes=(
            "Reads Bitbucket Cloud with read-only scopes. Only the chosen repositories of one "
            "workspace are synced. Bitbucket shows the readers of a private repository only to its "
            "administrators."
        ),
    ),
    reports_access=True,
    # Bitbucket gives every token the permissions of the consumer, whatever is asked for.
    account_link=ProviderAccountLink(scopes=("account",)),
    source_field="repositories",
    app_console_url="https://bitbucket.org/account/workspaces/",
    config_schema={
        "type": "object",
        "properties": {
            "repositories": {
                "type": "array",
                "items": {"type": "string", "pattern": f"^{_UUID}/{_UUID}$"},
                "minItems": 1,
                "maxItems": 500,
                "title": "Repositories",
                "description": (
                    "Only the repositories you choose are read, all from one workspace. Sign in as "
                    "an administrator of them, so that their readers are known."
                ),
            },
            "include_files": {
                "type": "boolean",
                "default": True,
                "title": "Documentation files",
                "description": "Read README, Markdown, and text files of the main branch.",
            },
            "include_pull_requests": {
                "type": "boolean",
                "default": True,
                "title": "Pull requests",
                "description": "Read pull requests with their comments.",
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
                "description": "For pull requests, by their last change.",
            },
        },
        "additionalProperties": False,
    },
    # Bitbucket Cloud documents neither a proof key nor an address to give a token back. The scopes
    # are fixed on the OAuth consumer and named in its answer, so one that may write is refused.
    oauth=ProviderOAuthConfig(
        authorization_endpoint="https://bitbucket.org/site/oauth2/authorize",
        token_endpoint="https://bitbucket.org/site/oauth2/access_token",
        token_endpoint_auth_method="client_secret_basic",
        refresh_sends_scope=False,
        default_scopes=("account", "repository", "pullrequest"),
        required_scopes=("account", "repository", "pullrequest"),
        # Part of ``account`` at Bitbucket; never asked for.
        optional_scopes=("email",),
    ),
)
