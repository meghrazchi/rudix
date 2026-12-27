"""Registration of the ServiceNow connector (metadata only)."""

from __future__ import annotations

from app.domains.connectors.providers.servicenow.settings import (
    DEFAULT_HISTORY_MONTHS,
    DEFAULT_TABLES,
    DEFAULT_TICKET_FIELDS,
    INSTANCE_PATTERN,
    MAX_HISTORY_MONTHS,
    MAX_KNOWLEDGE_BASES,
    READER_ROLES,
    TABLES,
    TICKET_FIELDS,
)
from app.domains.connectors.schemas.connectors import (
    ProviderCapabilities,
    ProviderOAuthConfig,
    ProviderRegistration,
)
from app.models.enums import ConnectorAuthType, ConnectorCapability

_HOST = "https://{instance}.service-now.com"

REGISTRATION = ProviderRegistration(
    key="servicenow",
    display_name="ServiceNow",
    capabilities=ProviderCapabilities(
        auth_type=ConnectorAuthType.oauth2,
        capabilities=frozenset(
            {
                ConnectorCapability.acls,
                ConnectorCapability.comments,
                ConnectorCapability.deep_links,
                ConnectorCapability.delta_sync,
                ConnectorCapability.deletions,
                ConnectorCapability.rate_limits,
            }
        ),
        max_page_size=100,
        notes=(
            "Published knowledge articles and tickets, read-only. Use a dedicated ServiceNow "
            "account with the time zone GMT. Request limits are set by each instance."
        ),
    ),
    config_schema={
        "type": "object",
        "required": ["instance"],
        "properties": {
            "instance": {
                "type": "string",
                "pattern": f"^{INSTANCE_PATTERN}$",
                "title": "Instance name",
                "description": "The part before .service-now.com, for example acme.",
            },
            "tables": {
                "type": "array",
                "items": {"type": "string", "enum": list(TABLES)},
                "default": list(DEFAULT_TABLES),
                "title": "Content",
                "description": "Knowledge articles, incidents, problems, and changes to sync.",
            },
            "knowledge_base_ids": {
                "type": "array",
                "items": {"type": "string", "pattern": "^[0-9A-Za-z_-]{1,32}$"},
                "maxItems": MAX_KNOWLEDGE_BASES,
                "title": "Knowledge base IDs",
                "description": "sys_id of each knowledge base. Leave blank for all.",
            },
            "history_months": {
                "type": "integer",
                "minimum": 1,
                "maximum": MAX_HISTORY_MONTHS,
                "default": DEFAULT_HISTORY_MONTHS,
                "title": "Ticket history (months)",
                "description": "Tickets not updated for longer are left out.",
            },
            "ticket_fields": {
                "type": "array",
                "items": {"type": "string", "enum": list(TICKET_FIELDS)},
                "default": list(DEFAULT_TICKET_FIELDS),
                "title": "Ticket fields",
                "description": "Fields added to the text of a ticket.",
            },
            "include_comments": {
                "type": "boolean",
                "default": True,
                "title": "Include customer-visible comments",
                "description": "Work notes are never read.",
            },
            "ticket_reader_roles": {
                "type": "array",
                "items": {"type": "string", "enum": list(READER_ROLES)},
                "default": [],
                "title": "Roles that may read every ticket",
                "description": (
                    "Choose a role only when all its members can open every synced ticket in "
                    "ServiceNow. Without a role only the caller and the opener see an incident."
                ),
            },
            "trust_user_emails": {
                "type": "boolean",
                "default": False,
                "title": "Match people by their ServiceNow email",
                "description": (
                    "Turn on only when emails come from your company directory and people "
                    "cannot change their own."
                ),
            },
        },
        "additionalProperties": False,
    },
    oauth=ProviderOAuthConfig(
        authorization_endpoint=f"{_HOST}/oauth_auth.do",
        token_endpoint=f"{_HOST}/oauth_token.do",
        # Scopes are set on the application in ServiceNow, not asked for here.
        endpoint_params={"instance": INSTANCE_PATTERN},
    ),
)
