"""Zendesk provider metadata. No I/O and no adapter import."""

from __future__ import annotations

from app.domains.connectors.schemas.account_link import ProviderAccountLink
from app.domains.connectors.schemas.connectors import (
    ProviderCapabilities,
    ProviderOAuthConfig,
    ProviderRateLimit,
    ProviderRegistration,
)
from app.models.enums import ConnectorAuthType, ConnectorCapability

PROVIDER_KEY = "zendesk"
# One lowercase DNS label: the only part of the host a customer can choose.
SUBDOMAIN_PATTERN = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"

_IDS = {
    "type": "array",
    "items": {"type": "string", "pattern": "^[0-9]{1,20}$"},
    "default": [],
}

REGISTRATION = ProviderRegistration(
    key=PROVIDER_KEY,
    display_name="Zendesk",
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
        rate_limits=(
            ProviderRateLimit(name="search_export", max_requests=100, window_seconds=60),
            ProviderRateLimit(name="deleted_tickets", max_requests=10, window_seconds=60),
        ),
        max_page_size=100,
        notes=(
            "Indexes Help Center articles and tickets with their comments. "
            "Tickets are readable only by agents who can open them in Zendesk."
        ),
    ),
    reports_access=True,
    app_console_url="https://support.zendesk.com/hc/en-us/articles/4408845965210",
    config_schema={
        "type": "object",
        "properties": {
            "subdomain": {
                "type": "string",
                "pattern": f"^{SUBDOMAIN_PATTERN}$",
                "title": "Zendesk subdomain",
                "description": "For acme.zendesk.com, enter acme.",
            },
            "include_articles": {
                "type": "boolean",
                "default": True,
                "title": "Include help center articles",
            },
            "include_tickets": {"type": "boolean", "default": True, "title": "Include tickets"},
            "include_all_ticket_statuses": {
                "type": "boolean",
                "default": False,
                "title": "Include tickets that are not solved yet",
            },
            "include_internal_notes": {
                "type": "boolean",
                "default": False,
                "title": "Include internal notes on tickets",
                "description": "Notes that only your team sees become part of the ticket text.",
            },
            "history_months": {
                "type": "integer",
                "minimum": 1,
                "maximum": 120,
                "default": 24,
                "title": "Months of ticket history",
            },
            "ticket_group_ids": {
                **_IDS,
                "title": "Only these ticket groups",
                "description": "Group numbers from Zendesk. Leave empty for all groups.",
            },
            "brand_ids": {
                **_IDS,
                "title": "Only these brands (tickets)",
                "description": "Brand numbers from Zendesk. Leave empty for all brands.",
            },
        },
        "required": ["subdomain"],
        "additionalProperties": False,
    },
    account_link=ProviderAccountLink(scopes=("users:read",)),
    oauth=ProviderOAuthConfig(
        authorization_endpoint="https://{subdomain}.zendesk.com/oauth/authorizations/new",
        token_endpoint="https://{subdomain}.zendesk.com/oauth/tokens",
        revoke_endpoint="https://{subdomain}.zendesk.com/api/v2/oauth/tokens/current",
        revoke_style="bearer_delete",
        # Zendesk wants the scope again when the code is exchanged.
        exchange_sends=("scope",),
        # Search export needs the broad read scope; it grants no write access.
        default_scopes=("read",),
        required_scopes=("read",),
        endpoint_params={"subdomain": SUBDOMAIN_PATTERN},
    ),
)
