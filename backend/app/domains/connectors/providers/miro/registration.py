"""Miro registration: metadata only, no I/O."""

from app.domains.connectors.providers.miro.config import (
    DEFAULT_MAX_MB,
    MAX_BOARDS,
    MAX_MB,
)
from app.domains.connectors.schemas.account_link import ProviderAccountLink
from app.domains.connectors.schemas.connectors import (
    ProviderCapabilities,
    ProviderOAuthConfig,
    ProviderRateLimit,
    ProviderRegistration,
)
from app.models.enums import ConnectorAuthType, ConnectorCapability

_SCOPES = ("boards:read",)
# Set on the app in Miro. The organization scopes are for Enterprise company admins and let
# Rudix match people by address. Miro may add the two viewing scopes by itself.
_OPTIONAL_SCOPES = (
    "identity:read",
    "team:read",
    "organizations:read",
    "organizations:teams:read",
)

REGISTRATION = ProviderRegistration(
    key="miro",
    display_name="Miro",
    capabilities=ProviderCapabilities(
        auth_type=ConnectorAuthType.oauth2,
        capabilities=frozenset(
            {
                ConnectorCapability.acls,
                ConnectorCapability.files,
                ConnectorCapability.delta_sync,
                ConnectorCapability.deletions,
                ConnectorCapability.deep_links,
                ConnectorCapability.rate_limits,
            }
        ),
        # 100,000 credits a minute; a page of board items costs 100.
        rate_limits=(ProviderRateLimit(name="miro_credits", max_requests=1000, window_seconds=60),),
        max_page_size=50,
        notes=(
            "Reads the text of chosen boards and the files uploaded to them. Miro gives no "
            "member addresses to other than Enterprise company admins: without "
            "organizations:read and organizations:teams:read on the app, synced boards stay "
            "closed until an administrator decides who may read them."
        ),
    ),
    config_schema={
        "type": "object",
        "required": ["boards"],
        "additionalProperties": False,
        "properties": {
            "boards": {
                "type": "array",
                "items": {"type": "string", "maxLength": 256},
                "minItems": 1,
                "maxItems": MAX_BOARDS,
                "title": "Boards",
                "description": "The Miro boards to search.",
            },
            "include_documents": {
                "type": "boolean",
                "default": True,
                "title": "Files on boards",
                "description": "Also search PDF, Word, and text files uploaded to the boards.",
            },
            "max_file_size_mb": {
                "type": "integer",
                "minimum": 1,
                "maximum": MAX_MB,
                "default": DEFAULT_MAX_MB,
                "title": "Largest file size (MB)",
                "description": "Larger files are left out.",
            },
        },
    },
    source_field="boards",
    reports_access=True,
    account_link=ProviderAccountLink(
        # No scope is needed to name the person; Miro shows what is set on the app.
        # One token per person, app, and team: a second sign-in ends the first one.
        shares_grant=True,
    ),
    app_console_url="https://miro.com/app/settings/user-profile/apps",
    oauth=ProviderOAuthConfig(
        authorization_endpoint="https://miro.com/oauth/authorize",
        token_endpoint="https://api.miro.com/v1/oauth/token",
        revoke_endpoint="https://api.miro.com/v2/oauth/revoke",
        revoke_style="access_json",
        default_scopes=_SCOPES,
        required_scopes=_SCOPES,
        optional_scopes=_OPTIONAL_SCOPES,
        refresh_sends_scope=False,
        token_metadata_fields={"team_id": "team_id"},
        account_id_field="team_id",
    ),
)
