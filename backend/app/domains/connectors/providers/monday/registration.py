"""monday.com provider metadata. No I/O and no adapter import."""

from __future__ import annotations

from app.domains.connectors.providers.monday.config import (
    DEFAULT_FILE_TYPES,
    DEFAULT_MAX_MB,
    ID_PATTERN,
    MAX_MB,
    MIME_TYPES,
)
from app.domains.connectors.providers.monday.queries import (
    ACCOUNT_KEY,
    API_VERSION,
    OWN_ACCOUNT,
)
from app.domains.connectors.schemas.account_link import ProviderAccountLink
from app.domains.connectors.schemas.connectors import (
    ConnectedAccountRequest,
    ProviderCapabilities,
    ProviderOAuthConfig,
    ProviderRateLimit,
    ProviderRegistration,
)
from app.models.enums import ConnectorAuthType, ConnectorCapability

PROVIDER_KEY = "monday"

_SCOPES = (
    "account:read",
    "assets:read",
    "boards:read",
    "docs:read",
    "me:read",
    "teams:read",
    "updates:read",
    "users:read",
    "workspaces:read",
)

REGISTRATION = ProviderRegistration(
    key=PROVIDER_KEY,
    display_name="monday.com",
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
        # The lowest plan; the daily limit is the one that matters.
        rate_limits=(
            ProviderRateLimit(name="calls_per_minute", max_requests=1000, window_seconds=60),
            ProviderRateLimit(name="calls_per_day", max_requests=200, window_seconds=86_400),
        ),
        max_page_size=500,
        notes=(
            "Reads the items of the chosen boards with their comments, docs, and files. "
            "Only people who can open a board in monday.com find its items."
        ),
    ),
    config_schema={
        "type": "object",
        "properties": {
            "board_ids": {
                "type": "array",
                "items": {"type": "string", "pattern": f"^{ID_PATTERN}$"},
                "title": "Boards and docs",
                "description": "The monday.com boards and docs to sync.",
            },
            "nothing_hidden": {
                "type": "boolean",
                "default": False,
                "title": "My boards have no hidden columns or items",
                "description": (
                    "monday.com does not tell Rudix about columns or items hidden from some "
                    "members. On the Pro and Enterprise plans only board owners find the "
                    "items until you confirm here that nothing is hidden."
                ),
            },
            "include_updates": {
                "type": "boolean",
                "default": True,
                "title": "Include updates (comments)",
            },
            "include_docs": {
                "type": "boolean",
                "default": True,
                "title": "Include docs attached to items",
            },
            "include_files": {
                "type": "boolean",
                "default": True,
                "title": "Include files attached to items",
            },
            "file_types": {
                "type": "array",
                "items": {"type": "string", "enum": list(MIME_TYPES)},
                "default": list(DEFAULT_FILE_TYPES),
                "title": "File types",
                "description": "Which files to sync: pdf, docx, txt, md, csv, or json.",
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
        "required": ["board_ids"],
        "additionalProperties": False,
    },
    source_field="board_ids",
    reports_access=True,
    # The Developer Center itself has another address in every account; this page leads there.
    app_console_url="https://developer.monday.com/apps/docs/the-developer-center",
    account_link=ProviderAccountLink(
        # The second one names the account, so that a person of another account is refused.
        scopes=("me:read", "account:read"),
        # Giving a token back ends the whole permission of that account.
        shares_grant=True,
    ),
    oauth=ProviderOAuthConfig(
        authorization_endpoint="https://auth.monday.com/oauth2/authorize",
        token_endpoint="https://auth.monday.com/oauth_ms/oauth/token",
        revoke_endpoint="https://auth.monday.com/oauth_ms/oauth/revoke",
        revoke_style="json",
        default_scopes=_SCOPES,
        required_scopes=_SCOPES,
        use_pkce=True,
        refresh_sends_scope=False,
        # The token answer does not name the account.
        connected_account=ConnectedAccountRequest(
            endpoint="https://api.monday.com/v2",
            body={"query": OWN_ACCOUNT.text, "variables": {}},
            headers={"API-Version": API_VERSION},
            fields={ACCOUNT_KEY: "data.me.account.id"},
        ),
    ),
)
