"""Provider metadata of the Azure DevOps connector (no I/O, no adapter import)."""

from __future__ import annotations

from app.domains.connectors.schemas.connectors import (
    ProviderCapabilities,
    ProviderExportFormat,
    ProviderOAuthConfig,
    ProviderRateLimit,
    ProviderRegistration,
)
from app.models.enums import ConnectorAuthType, ConnectorCapability

# Microsoft's fixed id of the Azure DevOps service; its permissions are named below it.
_RESOURCE = "499b84ac-1321-427f-aa17-267ca6975798"
_REQUIRED_SCOPES = tuple(
    f"{_RESOURCE}/{name}" for name in ("vso.profile", "vso.work", "vso.wiki", "vso.code")
)

REGISTRATION = ProviderRegistration(
    key="azure_devops",
    display_name="Azure DevOps",
    capabilities=ProviderCapabilities(
        auth_type=ConnectorAuthType.oauth2,
        capabilities=frozenset(
            {
                ConnectorCapability.acls,
                ConnectorCapability.comments,
                ConnectorCapability.deep_links,
                ConnectorCapability.deletions,
                ConnectorCapability.delta_sync,
                ConnectorCapability.files,
                ConnectorCapability.rate_limits,
            }
        ),
        # Microsoft counts load, not requests: 200 throughput units in five minutes per person.
        rate_limits=(
            ProviderRateLimit(name="throughput_units", max_requests=200, window_seconds=300),
        ),
        export_formats=(ProviderExportFormat(format="text", mime_type="text/plain"),),
        max_page_size=100,
        notes=(
            "Reads the chosen projects of one organization. Azure DevOps does not tell a "
            "read-only app who may open an item of a private project. Only the person who "
            "connects and administrators find those items, unless an administrator opens the "
            "source to everyone."
        ),
    ),
    source_field="projects",
    app_console_url=(
        "https://entra.microsoft.com/#view/Microsoft_AAD_RegisteredApps/ApplicationsListBlade"
    ),
    config_schema={
        "type": "object",
        "properties": {
            "projects": {
                "type": "array",
                "items": {
                    "type": "string",
                    "pattern": (
                        r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,47}[A-Za-z0-9])?/"
                        r"[0-9A-Fa-f]{8}(?:-[0-9A-Fa-f]{4}){3}-[0-9A-Fa-f]{12}$"
                    ),
                },
                "minItems": 1,
                "maxItems": 100,
                "title": "Projects",
                "description": "Only the projects you choose are read, all of one organization.",
            },
            "include_wikis": {
                "type": "boolean",
                "default": True,
                "title": "Wiki pages",
                "description": "Read the pages of project wikis and published code wikis.",
            },
            "include_work_items": {
                "type": "boolean",
                "default": True,
                "title": "Work items",
                "description": "Read work items with their comments.",
            },
            "include_files": {
                "type": "boolean",
                "default": True,
                "title": "Documentation files",
                "description": "Read README, Markdown, and text files of the repositories.",
            },
            "include_pull_requests": {
                "type": "boolean",
                "default": False,
                "title": "Pull requests",
                "description": "Read pull requests with their comments.",
            },
            "history_months": {
                "type": "integer",
                "minimum": 1,
                "maximum": 120,
                "default": 12,
                "title": "How many months back",
                "description": (
                    "For work items by their last change, for pull requests by their creation."
                ),
            },
        },
        "additionalProperties": False,
    },
    oauth=ProviderOAuthConfig(
        # Microsoft Entra ID. Azure DevOps does not accept personal accounts through it.
        authorization_endpoint=(
            "https://login.microsoftonline.com/organizations/oauth2/v2.0/authorize"
        ),
        token_endpoint="https://login.microsoftonline.com/organizations/oauth2/v2.0/token",
        revoke_endpoint=None,
        default_scopes=("offline_access", *_REQUIRED_SCOPES),
        required_scopes=_REQUIRED_SCOPES,
        # Microsoft does not list offline_access among the granted scopes.
        optional_scopes=("offline_access",),
        additional_authorization_params={"prompt": "select_account"},
    ),
)
