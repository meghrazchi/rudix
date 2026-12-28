"""What Rudix knows about Zoho CRM before a connection exists. No I/O."""

from __future__ import annotations

import re

from app.domains.connectors.schemas.connectors import (
    ProviderCapabilities,
    ProviderExportFormat,
    ProviderOAuthConfig,
    ProviderRateLimit,
    ProviderRegistration,
)
from app.models.enums import ConnectorAuthType, ConnectorCapability

# Zoho keeps every account in one data center with its own sign-in, API, and web address.
# Address ending of the account -> (API origin, web origin). Only data centers whose API
# address Zoho documents; the sign-in host is ``accounts.`` plus the ending.
DATA_CENTERS = {
    "zoho.com": ("https://www.zohoapis.com", "https://crm.zoho.com"),
    "zoho.eu": ("https://www.zohoapis.eu", "https://crm.zoho.eu"),
    "zoho.in": ("https://www.zohoapis.in", "https://crm.zoho.in"),
    "zoho.com.au": ("https://www.zohoapis.com.au", "https://crm.zoho.com.au"),
    "zoho.jp": ("https://www.zohoapis.jp", "https://crm.zoho.jp"),
    "zohocloud.ca": ("https://www.zohoapis.ca", "https://crm.zohocloud.ca"),
    "zoho.sa": ("https://www.zohoapis.sa", "https://crm.zoho.sa"),
    "zoho.ae": ("https://www.zohoapis.ae", "https://crm.zoho.ae"),
    "zoho.com.cn": ("https://www.zohoapis.com.cn", "https://crm.zoho.com.cn"),
}
_DATA_CENTER = f"(?:{'|'.join(re.escape(name) for name in DATA_CENTERS)})"
_ACCOUNTS = "https://accounts.{zoho_domain}/oauth/v2"

OBJECT_TYPES = ("deals", "accounts", "leads", "solutions")
SCOPES = (
    "ZohoCRM.modules.deals.READ",
    "ZohoCRM.modules.accounts.READ",
    "ZohoCRM.modules.leads.READ",
    "ZohoCRM.modules.solutions.READ",
    "ZohoCRM.modules.notes.READ",
    "ZohoCRM.users.READ",
    "ZohoCRM.org.READ",
    "ZohoCRM.settings.data_sharing.READ",
    "ZohoCRM.settings.fields.READ",
    "ZohoCRM.settings.profiles.READ",
    "ZohoCRM.settings.roles.READ",
)

REGISTRATION = ProviderRegistration(
    key="zoho_crm",
    display_name="Zoho CRM",
    app_console_url="https://api-console.zoho.com/",
    reports_access=True,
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
        # The Free edition; paid editions start at 50,000 credits a day.
        rate_limits=(
            ProviderRateLimit(name="daily_credits", max_requests=5000, window_seconds=86400),
        ),
        export_formats=(ProviderExportFormat(format="text", mime_type="text/plain"),),
        max_page_size=200,
        notes=(
            "Reads deals, accounts, leads, and solutions with their notes. Sign in as a "
            "Zoho CRM administrator. No mail is read."
        ),
    ),
    config_schema={
        "type": "object",
        "properties": {
            "zoho_domain": {
                "type": "string",
                "enum": list(DATA_CENTERS),
                "pattern": f"^{_DATA_CENTER}$",
                "title": "Your Zoho address",
                "description": (
                    "The end of the address you open Zoho CRM with, for example zoho.eu for "
                    "crm.zoho.eu."
                ),
            },
            "objects": {
                "type": "array",
                "items": {"type": "string", "enum": list(OBJECT_TYPES)},
                "minItems": 1,
                "default": list(OBJECT_TYPES),
                "title": "What to sync",
                "description": "Deals, accounts, leads, and solutions.",
            },
            "include_notes": {
                "type": "boolean",
                "default": True,
                "title": "Include notes",
                "description": "Add the notes written on each record.",
            },
        },
        "required": ["zoho_domain"],
        "additionalProperties": False,
    },
    oauth=ProviderOAuthConfig(
        authorization_endpoint=f"{_ACCOUNTS}/auth",
        token_endpoint=f"{_ACCOUNTS}/token",
        revoke_endpoint=f"{_ACCOUNTS}/token/revoke",
        endpoint_params={"zoho_domain": _DATA_CENTER},
        default_scopes=SCOPES,
        required_scopes=SCOPES,
        scope_separator=",",
        refresh_sends_scope=False,
        # Without both, a second sign-in of the same person returns no refresh token.
        additional_authorization_params={"access_type": "offline", "prompt": "consent"},
        token_metadata_fields={"api_domain": "api_domain"},
    ),
)
