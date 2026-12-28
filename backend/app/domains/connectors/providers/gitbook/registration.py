"""GitBook provider metadata. No I/O and no adapter import."""

from __future__ import annotations

from app.domains.connectors.schemas.connectors import (
    ProviderCapabilities,
    ProviderRateLimit,
    ProviderRegistration,
)
from app.domains.connectors.schemas.sign_in import ProviderKeySignIn, SignInField
from app.models.enums import ConnectorAuthType, ConnectorCapability

PROVIDER_KEY = "gitbook"
ID_PATTERN = r"[A-Za-z0-9_\-]{1,64}"
SOURCE_PATTERN = rf"(space|collection):{ID_PATTERN}"
TOKEN_PATTERN = r"[!-~]{8,512}"
MAX_SOURCES = 200

REGISTRATION = ProviderRegistration(
    key=PROVIDER_KEY,
    display_name="GitBook",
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
        rate_limits=(ProviderRateLimit(name="token", max_requests=5000, window_seconds=3600),),
        max_page_size=50,
        notes=(
            "Indexes the pages of the chosen spaces and collections as Markdown. Open change "
            "requests and uploaded files are left out."
        ),
    ),
    config_schema={
        "type": "object",
        "properties": {
            "sources": {
                "type": "array",
                "items": {"type": "string", "pattern": f"^{SOURCE_PATTERN}$"},
                "title": "Spaces and collections",
                "description": "The GitBook spaces and collections whose pages are synced.",
            },
            "organization_id": {
                "type": "string",
                "default": "",
                "pattern": f"^({ID_PATTERN})?$",
                "title": "Organization ID",
                "description": "Needed only when the token reaches more than one organization.",
            },
        },
        "required": ["sources"],
        "additionalProperties": False,
    },
    source_field="sources",
    sign_in=ProviderKeySignIn(
        fields=(
            SignInField(
                name="api_token",
                title="API token",
                help="A read-only token from the developer settings of your GitBook account.",
                secret=True,
                pattern=TOKEN_PATTERN,
                max_length=512,
            ),
        ),
        settings=("organization_id",),
        instruction="As an organization administrator, create a read-only API token in your "
        "GitBook developer settings and enter it here.",
    ),
    reports_access=True,
    app_console_url="https://app.gitbook.com/account/developer",
)
