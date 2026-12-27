"""Shortcut provider metadata. No I/O and no adapter import."""

from __future__ import annotations

from app.domains.connectors.schemas.connectors import (
    ProviderCapabilities,
    ProviderRateLimit,
    ProviderRegistration,
)
from app.domains.connectors.schemas.sign_in import ProviderKeySignIn, SignInField
from app.models.enums import ConnectorAuthType, ConnectorCapability

PROVIDER_KEY = "shortcut"
# Read-only tokens start with ``sct_r_``; older ones with ``sct_ro_``.
TOKEN_PATTERN = r"sct_(r|ro)_[A-Za-z0-9_.\-]{8,500}"

REGISTRATION = ProviderRegistration(
    key=PROVIDER_KEY,
    display_name="Shortcut",
    capabilities=ProviderCapabilities(
        auth_type=ConnectorAuthType.api_token,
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
        rate_limits=(ProviderRateLimit(name="requests", max_requests=200, window_seconds=60),),
        max_page_size=100,
        notes=(
            "Reads the stories, epics, iterations, and objectives of one workspace. Every active "
            "person of the workspace can read them. Attached files are not read."
        ),
    ),
    config_schema={
        "type": "object",
        "properties": {
            "include_epics": {"type": "boolean", "default": True, "title": "Include epics"},
            "include_planning": {
                "type": "boolean",
                "default": True,
                "title": "Include iterations and objectives",
            },
            "include_archived": {
                "type": "boolean",
                "default": True,
                "title": "Include archived items",
            },
            "include_documents": {
                "type": "boolean",
                "default": False,
                "title": "Include Docs",
                "description": (
                    "Shortcut does not say who may read a Doc, so nobody can find them in "
                    "Rudix yet."
                ),
            },
        },
        "additionalProperties": False,
    },
    reports_access=True,
    app_console_url="https://app.shortcut.com/settings/account/api-tokens",
    sign_in=ProviderKeySignIn(
        fields=(
            SignInField(
                name="api_token",
                title="Read-only API token",
                help="Create it under Settings, Account, API Tokens. It starts with sct_r_.",
                secret=True,
                pattern=f"^{TOKEN_PATTERN}$",
                max_length=512,
            ),
        ),
        instruction=(
            "In Shortcut, open Settings, API Tokens and create a token with read-only access "
            "for the workspace to sync."
        ),
    ),
)
