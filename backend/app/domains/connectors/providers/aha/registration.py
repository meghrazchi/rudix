"""Aha! provider metadata. No I/O and no adapter import."""

from __future__ import annotations

from app.domains.connectors.schemas.connectors import (
    ProviderCapabilities,
    ProviderOAuthConfig,
    ProviderRateLimit,
    ProviderRegistration,
)
from app.models.enums import ConnectorAuthType, ConnectorCapability

PROVIDER_KEY = "aha"
# One lowercase DNS label in front of .aha.io, and not one of Aha!'s own hosts.
SUBDOMAIN_PATTERN = r"(?!(?:secure|www)$)[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
WORKSPACE_PATTERN = r"[0-9]{1,30}"
MAX_WORKSPACES = 50

REGISTRATION = ProviderRegistration(
    key=PROVIDER_KEY,
    display_name="Aha!",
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
        # Per account, shared with every other integration of the customer.
        rate_limits=(
            ProviderRateLimit(name="per_minute", max_requests=300, window_seconds=60),
            ProviderRateLimit(name="per_second", max_requests=20, window_seconds=1),
        ),
        max_page_size=50,
        notes=(
            "Indexes features with their requirements and comments, epics, releases, "
            "initiatives, goals, and documents of the workspaces you choose. Sign in as an "
            "administrator, or nobody can be matched to what they may read."
        ),
    ),
    reports_access=True,
    source_field="workspaces",
    app_console_url="https://secure.aha.io/oauth/applications",
    config_schema={
        "type": "object",
        "properties": {
            "subdomain": {
                "type": "string",
                "pattern": f"^{SUBDOMAIN_PATTERN}$",
                "title": "Aha! account address",
                "description": "For acme.aha.io, enter acme.",
            },
            "workspaces": {
                "type": "array",
                "items": {"type": "string", "pattern": f"^{WORKSPACE_PATTERN}$"},
                "minItems": 1,
                "maxItems": MAX_WORKSPACES,
                "title": "Workspaces",
                "description": "The Aha! workspaces to sync.",
            },
            "include_documents": {
                "type": "boolean",
                "default": True,
                "title": "Include documents",
                "description": (
                    "Aha! does not say who may read a document, so they stay closed while "
                    "permissions from the source apply."
                ),
            },
            "include_ideas": {"type": "boolean", "default": False, "title": "Include ideas"},
        },
        "required": ["subdomain", "workspaces"],
        "additionalProperties": False,
    },
    # Aha! documents no scopes, no refresh token, and no address to give a token back.
    oauth=ProviderOAuthConfig(
        authorization_endpoint="https://{subdomain}.aha.io/oauth/authorize",
        token_endpoint="https://{subdomain}.aha.io/oauth/token",
        endpoint_params={"subdomain": SUBDOMAIN_PATTERN},
    ),
)
