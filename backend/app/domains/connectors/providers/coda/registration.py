"""Coda provider metadata. No I/O and no adapter import."""

from __future__ import annotations

from app.domains.connectors.providers.coda.config import SOURCE_PATTERN, WORKSPACE_PATTERN
from app.domains.connectors.schemas.connectors import (
    ProviderCapabilities,
    ProviderRateLimit,
    ProviderRegistration,
)
from app.domains.connectors.schemas.sign_in import ProviderKeySignIn, SignInField
from app.models.enums import ConnectorAuthType, ConnectorCapability

PROVIDER_KEY = "coda"

REGISTRATION = ProviderRegistration(
    key=PROVIDER_KEY,
    display_name="Coda",
    capabilities=ProviderCapabilities(
        auth_type=ConnectorAuthType.api_token,
        capabilities=frozenset(
            {
                ConnectorCapability.acls,
                ConnectorCapability.deep_links,
                ConnectorCapability.deletions,
                ConnectorCapability.delta_sync,
                ConnectorCapability.rate_limits,
            }
        ),
        rate_limits=(
            ProviderRateLimit(name="reads", max_requests=100, window_seconds=6),
            ProviderRateLimit(name="doc_lists", max_requests=4, window_seconds=6),
        ),
        max_page_size=100,
        notes=(
            "Reads the pages and table rows of the chosen Coda docs and folders. "
            "A published link alone gives nobody access in Rudix."
        ),
    ),
    config_schema={
        "type": "object",
        "properties": {
            "sources": {
                "type": "array",
                "items": {"type": "string", "pattern": f"^{SOURCE_PATTERN}$"},
                "title": "Docs and folders",
                "description": "The Coda docs and folders to sync.",
            },
            "include_rows": {
                "type": "boolean",
                "default": True,
                "title": "Include table rows",
            },
            "workspace_id": {
                "type": "string",
                "pattern": f"^({WORKSPACE_PATTERN})?$",
                "default": "",
                "title": "Workspace ID",
                "description": "Leave empty for the workspace of the API token.",
            },
        },
        "required": ["sources"],
        "additionalProperties": False,
    },
    source_field="sources",
    reports_access=True,
    app_console_url="https://coda.io/account",
    sign_in=ProviderKeySignIn(
        fields=(
            SignInField(
                name="api_token",
                title="API token",
                help="Create it under Account settings, API settings.",
                secret=True,
                pattern="^[A-Za-z0-9._-]{16,256}$",
                max_length=256,
            ),
        ),
        instruction=(
            "In Coda, open Account settings and generate an API token with read access only. "
            "Use an account that can open the docs and folders to sync."
        ),
    ),
)
