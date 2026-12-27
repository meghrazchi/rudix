"""Zendesk provider metadata. No I/O and no adapter import."""

from __future__ import annotations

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
TICKET_FIELDS = ("status", "priority", "type", "tags", "created")
DEFAULT_TICKET_FIELDS = ("status", "priority", "type", "tags")

_IDS = {"type": "array", "items": {"type": "string", "pattern": "^[0-9]{1,20}$"}}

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
    config_schema={
        "type": "object",
        "properties": {
            "subdomain": {
                "type": "string",
                "pattern": f"^{SUBDOMAIN_PATTERN}$",
                "title": "Subdomain",
                "description": "The 'acme' of acme.zendesk.com.",
            },
            "include_articles": {
                "type": "boolean",
                "default": True,
                "title": "Include Help Center articles",
            },
            "include_tickets": {"type": "boolean", "default": True, "title": "Include tickets"},
            "include_all_ticket_statuses": {
                "type": "boolean",
                "default": False,
                "title": "Include unsolved tickets",
                "description": "Off: only solved and closed tickets.",
            },
            "include_internal_notes": {
                "type": "boolean",
                "default": False,
                "title": "Include internal notes",
                "description": "Internal notes become part of the ticket text.",
            },
            "ticket_group_ids": {**_IDS, "title": "Ticket group IDs"},
            "brand_ids": {**_IDS, "title": "Brand IDs (tickets)"},
            "history_months": {
                "type": "integer",
                "minimum": 1,
                "maximum": 120,
                "default": 24,
                "title": "Ticket history (months)",
            },
            "ticket_fields": {
                "type": "array",
                "items": {"type": "string", "enum": list(TICKET_FIELDS)},
                "default": list(DEFAULT_TICKET_FIELDS),
                "title": "Ticket fields in the text",
            },
            "custom_field_ids": {**_IDS, "title": "Custom ticket field IDs in the text"},
        },
        "required": ["subdomain"],
        "additionalProperties": False,
    },
    oauth=ProviderOAuthConfig(
        authorization_endpoint="https://{subdomain}.zendesk.com/oauth/authorizations/new",
        token_endpoint="https://{subdomain}.zendesk.com/oauth/tokens",
        # Zendesk revokes with DELETE, which the shared client does not send.
        revoke_endpoint=None,
        # Search export needs the broad read scope; it grants no write access.
        default_scopes=("read",),
        required_scopes=("read",),
        endpoint_params={"subdomain": SUBDOMAIN_PATTERN},
    ),
)
