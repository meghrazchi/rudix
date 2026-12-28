"""Registration of the ServiceNow connector (metadata only)."""

from __future__ import annotations

from app.domains.connectors.providers.servicenow.settings import (
    DEFAULT_HISTORY_MONTHS,
    DEFAULT_TABLES,
    INSTANCE_PATTERN,
    MAX_HISTORY_MONTHS,
    MAX_KNOWLEDGE_BASES,
    READER_ROLES,
    TABLES,
)
from app.domains.connectors.schemas.account_link import ProviderAccountLink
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
    app_console_url=(
        "https://www.servicenow.com/docs/r/platform-security/authentication/"
        "t_CreateEndpointforExternalClients.html"
    ),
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
                "title": "ServiceNow address",
                "description": "Only the part before .service-now.com, for example acme.",
            },
            "tables": {
                "type": "array",
                "items": {"type": "string", "enum": list(TABLES)},
                "minItems": 1,
                "default": list(DEFAULT_TABLES),
                "title": "What to sync",
                "description": "Knowledge articles, incidents, problems, or changes.",
            },
            "knowledge_base_ids": {
                "type": "array",
                "items": {"type": "string", "pattern": "^[0-9A-Za-z_-]{1,32}$"},
                "maxItems": MAX_KNOWLEDGE_BASES,
                "default": [],
                "title": "Only these knowledge bases",
                "description": "The ID (sys_id) of each one. Leave empty for all.",
            },
            "history_months": {
                "type": "integer",
                "minimum": 1,
                "maximum": MAX_HISTORY_MONTHS,
                "default": DEFAULT_HISTORY_MONTHS,
                "title": "Months of tickets",
                "description": "Older tickets without changes are left out.",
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
    account_link=ProviderAccountLink(
        # Scopes are set on the application in ServiceNow, not asked for here.
    ),
    oauth=ProviderOAuthConfig(
        authorization_endpoint=f"{_HOST}/oauth_auth.do",
        token_endpoint=f"{_HOST}/oauth_token.do",
        # Scopes are set on the application in ServiceNow, not asked for here. Without any, the
        # token answer names this one.
        optional_scopes=("useraccount",),
        accepts_operator_scopes=True,
        refresh_sends_scope=False,
        endpoint_params={"instance": INSTANCE_PATTERN},
        exchange_sends=("state",),
    ),
)
