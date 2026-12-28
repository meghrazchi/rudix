"""Registration metadata of the SharePoint and OneDrive connector. No I/O."""

from __future__ import annotations

from app.domains.connectors.schemas.account_link import ProviderAccountLink
from app.domains.connectors.schemas.connectors import (
    ProviderCapabilities,
    ProviderExportFormat,
    ProviderOAuthConfig,
    ProviderRateLimit,
    ProviderRegistration,
)
from app.models.enums import ConnectorAuthType, ConnectorCapability

PROVIDER_KEY = "microsoft-sharepoint-onedrive"

# Delegated scopes. Without the two that are required there are no files.
_REQUIRED_SCOPES = ("Files.Read.All", "Sites.Read.All")
# Who a person is, their address, and who is in a group. Without them a file stays closed for
# the people concerned.
_READER_SCOPES = ("User.Read", "User.ReadBasic.All")
# Needs the consent of an administrator, so the setup page asks before it is requested.
_GROUP_SCOPES = ("GroupMember.ReadBasic.All",)

REGISTRATION = ProviderRegistration(
    key=PROVIDER_KEY,
    display_name="Microsoft SharePoint / OneDrive",
    capabilities=ProviderCapabilities(
        auth_type=ConnectorAuthType.oauth2,
        capabilities=frozenset(
            {
                ConnectorCapability.acls,
                ConnectorCapability.deep_links,
                ConnectorCapability.delta_sync,
                ConnectorCapability.deletions,
                ConnectorCapability.files,
                ConnectorCapability.folders,
                ConnectorCapability.rate_limits,
            }
        ),
        rate_limits=(ProviderRateLimit(name="graph_api", max_requests=10_000, window_seconds=60),),
        export_formats=(
            ProviderExportFormat(format="pdf", mime_type="application/pdf"),
            ProviderExportFormat(format="text", mime_type="text/plain"),
        ),
        max_page_size=200,
        notes=(
            "Reads files of the chosen SharePoint sites, document libraries, and OneDrive. "
            "Files are found by the people and groups that can open them in Microsoft 365. "
            "Members of groups are read only when an administrator allows it. A link for the "
            "whole organization names nobody and opens nothing."
        ),
    ),
    config_schema={
        "type": "object",
        "properties": {
            "site_ids": {
                "type": "array",
                "items": {"type": "string"},
                "maxItems": 100,
                "title": "Sites, libraries, and OneDrive",
                "description": (
                    "A site is read with all its libraries. Pick a single library to read less."
                ),
                "default": [],
            },
            "drive_ids": {
                "type": "array",
                "items": {"type": "string"},
                "title": "Library or drive IDs",
                "description": (
                    "For a library that is not in the list, in the form drive:<drive-id>. "
                    "When set, only these are read and the choice from the list does not count."
                ),
                "default": [],
            },
            "folder_ids": {
                "type": "array",
                "items": {"type": "string"},
                "title": "Folder IDs",
                "description": (
                    "To read only some folders, in the form folder:<drive-id>:<folder-id>. "
                    "When set, only these are read and every other choice does not count."
                ),
                "default": [],
            },
            "allowed_file_types": {
                "type": "array",
                "items": {"type": "string"},
                "title": "Allowed file types",
                "description": (
                    "MIME types or file endings, such as application/pdf or docx. "
                    "Leave empty for all types Rudix can read."
                ),
                "default": [],
            },
            "max_file_size_mb": {
                "type": "integer",
                "minimum": 1,
                "maximum": 10_240,
                "title": "Max file size (MB)",
                "description": "Larger files are left out.",
                "default": 250,
            },
            "permission_import_behavior": {
                "type": "string",
                "enum": ["none", "direct"],
                "title": "Read permissions",
                "description": (
                    "direct: read who can open each file. none: do not read it. When the "
                    "connection follows the permissions of the source, none keeps files closed."
                ),
                "default": "direct",
            },
        },
        "additionalProperties": False,
    },
    reports_access=True,
    source_field="site_ids",
    # Connections from before the list have their choice in drive_ids or folder_ids. With no
    # choice at all the adapter ends the sync with a message.
    source_optional=True,
    app_console_url=(
        "https://entra.microsoft.com/#view/Microsoft_AAD_RegisteredApps/ApplicationsListBlade"
    ),
    account_link=ProviderAccountLink(
        scopes=("User.Read",),
        # At the tenant of the connection: that is where guests have the listed id, and
        # nobody can sign in with an account that is not in it.
        authorization_endpoint="https://login.microsoftonline.com/{tenant}/oauth2/v2.0/authorize",
        token_endpoint="https://login.microsoftonline.com/{tenant}/oauth2/v2.0/token",
        endpoint_params={"tenant": r"[0-9a-fA-F]{8}(-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}"},
    ),
    oauth=ProviderOAuthConfig(
        authorization_endpoint="https://login.microsoftonline.com/common/oauth2/v2.0/authorize",
        token_endpoint="https://login.microsoftonline.com/common/oauth2/v2.0/token",
        revoke_endpoint=None,
        default_scopes=("offline_access", *_REQUIRED_SCOPES, *_READER_SCOPES),
        required_scopes=_REQUIRED_SCOPES,
        # Microsoft does not list offline_access among the granted scopes.
        optional_scopes=("offline_access", *_READER_SCOPES, *_GROUP_SCOPES),
        additional_authorization_params={"prompt": "select_account"},
    ),
)
