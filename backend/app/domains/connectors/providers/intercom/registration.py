"""Intercom provider metadata. No I/O and no adapter import."""

from __future__ import annotations

from types import MappingProxyType

from app.domains.connectors.schemas.connectors import (
    ProviderCapabilities,
    ProviderOAuthConfig,
    ProviderRateLimit,
    ProviderRegistration,
)
from app.models.enums import ConnectorAuthType, ConnectorCapability

PROVIDER_KEY = "intercom"
# Every host this connector talks to: where a workspace is opened, its API, and its region as
# Intercom names it. The address chosen by the admin must be one of the keys.
REGIONS = MappingProxyType(
    {
        "app.intercom.com": ("api.intercom.io", "US"),
        "app.eu.intercom.com": ("api.eu.intercom.io", "EU"),
        "app.au.intercom.com": ("api.au.intercom.io", "AU"),
    }
)
ADDRESS_PATTERN = r"app\.(?:eu\.|au\.)?intercom\.com"
MAX_HISTORY_MONTHS = 60
DEFAULT_HISTORY_MONTHS = 12

REGISTRATION = ProviderRegistration(
    key=PROVIDER_KEY,
    display_name="Intercom",
    capabilities=ProviderCapabilities(
        auth_type=ConnectorAuthType.oauth2,
        capabilities=frozenset(
            {
                ConnectorCapability.acls,
                ConnectorCapability.deep_links,
                ConnectorCapability.deletions,
                ConnectorCapability.delta_sync,
                ConnectorCapability.rate_limits,
            }
        ),
        # 10,000 a minute per app, given out in windows of ten seconds.
        rate_limits=(ProviderRateLimit(name="app", max_requests=1667, window_seconds=10),),
        max_page_size=50,
        notes=(
            "Indexes published help center articles and internal articles. Conversations with "
            "customers are left out until an administrator switches them on."
        ),
    ),
    reports_access=True,
    app_console_url="https://app.intercom.com/a/apps/_/developer-hub",
    config_schema={
        "type": "object",
        "properties": {
            "workspace_address": {
                "type": "string",
                # The empty first entry makes the admin choose instead of overlooking the region.
                "enum": ["", *REGIONS],
                "pattern": f"^{ADDRESS_PATTERN}$",
                "title": "Address of your Intercom workspace",
                "description": "What the browser shows when you are signed in to Intercom.",
            },
            "include_articles": {
                "type": "boolean",
                "default": True,
                "title": "Include help center articles",
            },
            "include_internal_articles": {
                "type": "boolean",
                "default": True,
                "title": "Include internal articles",
                "description": "Only your Intercom teammates can read them.",
            },
            "include_conversations": {
                "type": "boolean",
                "default": False,
                "title": "Include closed conversations with customers",
                "description": (
                    "They contain personal data of your customers. "
                    "Only the assigned teammate can read a conversation."
                ),
            },
            "history_months": {
                "type": "integer",
                "minimum": 1,
                "maximum": MAX_HISTORY_MONTHS,
                "default": DEFAULT_HISTORY_MONTHS,
                "title": "Months of conversation history",
            },
        },
        "required": ["workspace_address"],
        "additionalProperties": False,
    },
    # Intercom has no scope parameter: the permissions are ticked on the app in the Developer Hub
    # (docs/connectors/intercom.md). Its tokens do not expire and there is no refresh.
    oauth=ProviderOAuthConfig(
        authorization_endpoint="https://{workspace_address}/oauth",
        token_endpoint="https://api.intercom.io/auth/eagle/token",
        revoke_endpoint="https://api.intercom.io/auth/uninstall",
        revoke_style="bearer_post",
        endpoint_params={"workspace_address": ADDRESS_PATTERN},
        # ``read_conversations`` too, once conversations are switched on.
        app_permissions=("read_articles_scope", "read_content", "read_admins"),
    ),
)
