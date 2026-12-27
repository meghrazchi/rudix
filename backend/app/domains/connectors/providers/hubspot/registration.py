"""What Rudix knows about HubSpot before a connection exists. No I/O."""

from __future__ import annotations

from app.domains.connectors.schemas.connectors import (
    ProviderCapabilities,
    ProviderExportFormat,
    ProviderOAuthConfig,
    ProviderRateLimit,
    ProviderRegistration,
)
from app.models.enums import ConnectorAuthType, ConnectorCapability

OBJECT_TYPES = ("companies", "deals", "tickets")
MAX_HISTORY_MONTHS = 240

_DEFAULT_SCOPES = (
    "oauth",
    "crm.objects.companies.read",
    "crm.objects.deals.read",
    "crm.objects.tickets.read",
    "crm.objects.owners.read",
    "crm.objects.users.read",
)
# Not requested unless an admin adds them: older apps, and accounts where notes need them.
_EXTRA_SCOPES = ("tickets", "settings.users.read", "crm.objects.contacts.read")


def _fields(title: str) -> dict[str, object]:
    return {
        "type": "array",
        "items": {"type": "string"},
        "default": [],
        "title": title,
        "description": "HubSpot's internal field names, for example annualrevenue.",
    }


REGISTRATION = ProviderRegistration(
    key="hubspot",
    display_name="HubSpot",
    app_console_url=(
        "https://developers.hubspot.com/docs/apps/developer-platform/build-apps/"
        "authentication/oauth/working-with-oauth"
    ),
    reports_access=True,
    capabilities=ProviderCapabilities(
        auth_type=ConnectorAuthType.oauth2,
        capabilities=frozenset(
            {
                ConnectorCapability.comments,
                ConnectorCapability.acls,
                ConnectorCapability.delta_sync,
                ConnectorCapability.rate_limits,
            }
        ),
        rate_limits=(
            ProviderRateLimit(name="oauth_app", max_requests=110, window_seconds=10),
            ProviderRateLimit(name="search", max_requests=5, window_seconds=1),
        ),
        export_formats=(ProviderExportFormat(format="text", mime_type="text/plain"),),
        max_page_size=100,
    ),
    config_schema={
        "type": "object",
        "properties": {
            "objects": {
                "type": "array",
                "items": {"type": "string", "enum": list(OBJECT_TYPES)},
                "default": list(OBJECT_TYPES),
                "title": "What to sync",
                "description": "Companies, deals, and support tickets.",
            },
            "history_months": {
                "type": "integer",
                "minimum": 0,
                "maximum": MAX_HISTORY_MONTHS,
                "default": 0,
                "title": "How far back (months)",
                "description": "Only records changed in this many months. 0 means all.",
            },
            "include_notes": {
                "type": "boolean",
                "default": True,
                "title": "Include notes",
                "description": "Add the notes written on each record.",
            },
            "company_properties": _fields("More company fields"),
            "deal_properties": _fields("More deal fields"),
            "ticket_properties": _fields("More ticket fields"),
        },
        "additionalProperties": False,
    },
    oauth=ProviderOAuthConfig(
        authorization_endpoint="https://app.hubspot.com/oauth/authorize",
        token_endpoint="https://api.hubapi.com/oauth/2026-09/token",
        revoke_endpoint="https://api.hubapi.com/oauth/2026-09/token/revoke",
        default_scopes=_DEFAULT_SCOPES,
        required_scopes=("oauth",),
        optional_scopes=(*_DEFAULT_SCOPES[1:], *_EXTRA_SCOPES),
        token_metadata_fields={"hub_id": "hub_id"},
        account_id_field="hub_id",
        refresh_sends_scope=False,
    ),
)
