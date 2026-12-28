from __future__ import annotations

from app.domains.connectors.provider_discovery import discover_provider_modules
from app.domains.connectors.schemas.account_link import ProviderAccountLink
from app.domains.connectors.schemas.connectors import (
    ProviderCapabilities,
    ProviderExportFormat,
    ProviderOAuthConfig,
    ProviderRateLimit,
    ProviderRegistration,
)
from app.models.enums import ConnectorAuthType, ConnectorCapability


class ProviderRegistryError(ValueError):
    """Raised when provider registration metadata is invalid."""


class ProviderRegistry:
    def __init__(self) -> None:
        self._providers: dict[str, ProviderRegistration] = {}

    def register(self, provider: ProviderRegistration) -> None:
        if provider.key in self._providers:
            raise ProviderRegistryError(f"connector provider already registered: {provider.key}")
        self._providers[provider.key] = provider

    def get(self, provider_key: str) -> ProviderRegistration | None:
        return self._providers.get(provider_key.strip().lower())

    def require(self, provider_key: str) -> ProviderRegistration:
        provider = self.get(provider_key)
        if provider is None:
            raise ProviderRegistryError(f"connector provider is not registered: {provider_key}")
        return provider

    def validate_scopes(
        self,
        provider_key: str,
        requested_scopes: list[str] | tuple[str, ...] | None,
    ) -> list[str]:
        provider = self.require(provider_key)
        if provider.oauth is None:
            if requested_scopes:
                raise ProviderRegistryError(
                    f"connector provider does not accept OAuth scopes: {provider.key}"
                )
            return []

        scopes = _dedupe_scopes(requested_scopes or provider.oauth.default_scopes)
        missing_required = set(provider.oauth.required_scopes).difference(scopes)
        if missing_required:
            missing_text = ", ".join(sorted(missing_required))
            raise ProviderRegistryError(
                f"requested OAuth scopes are missing required scopes: {missing_text}"
            )

        unsupported = set(scopes).difference(provider.oauth.allowed_scopes)
        if unsupported:
            unsupported_text = ", ".join(sorted(unsupported))
            raise ProviderRegistryError(
                f"requested OAuth scopes are not allowed for {provider.key}: {unsupported_text}"
            )
        return scopes

    def list(self) -> list[ProviderRegistration]:
        return [self._providers[key] for key in sorted(self._providers)]


def build_default_provider_registry() -> ProviderRegistry:
    registry = ProviderRegistry()
    for provider in (
        _confluence_provider(),
        _google_drive_provider(),
        _microsoft_sharepoint_onedrive_provider(),
        _notion_provider(),
        # Self-contained packages must report access (docs/39_BUILDING_A_CONNECTOR.md).
        *(
            module.REGISTRATION.model_copy(update={"reports_access": True})
            for module in discover_provider_modules("registration")
        ),
    ):
        registry.register(provider)
    return registry


def _confluence_provider() -> ProviderRegistration:
    return ProviderRegistration(
        key="confluence",
        display_name="Confluence",
        capabilities=ProviderCapabilities(
            auth_type=ConnectorAuthType.oauth2,
            capabilities=frozenset(
                {
                    ConnectorCapability.attachments,
                    ConnectorCapability.comments,
                    ConnectorCapability.acls,
                    ConnectorCapability.delta_sync,
                    ConnectorCapability.export_formats,
                    ConnectorCapability.folders,
                    ConnectorCapability.rate_limits,
                    ConnectorCapability.webhooks,
                }
            ),
            rate_limits=(ProviderRateLimit(name="rest_api", max_requests=500, window_seconds=60),),
            export_formats=(
                ProviderExportFormat(format="storage", mime_type="text/html"),
                ProviderExportFormat(format="atlas_doc", mime_type="application/json"),
            ),
            max_page_size=100,
            notes=(
                "Reads the pages of the spaces you choose, each only for the people who can open "
                "it in Confluence. Sign in with an account that can open these spaces and their "
                "restricted pages: what it cannot open is not synced."
            ),
        ),
        config_schema={
            "type": "object",
            "properties": {
                "space_keys": {
                    "type": "array",
                    "items": {"type": "string"},
                    "title": "Spaces",
                    "description": "Sync the pages of these spaces. All must be on the same site.",
                    "default": [],
                },
                "cql_filter": {
                    "type": "string",
                    "title": "CQL filter",
                    "description": "Additional Confluence query predicate applied to every sync.",
                    "default": "",
                },
                "include_comments": {
                    "type": "boolean",
                    "title": "Include page comments",
                    "description": (
                        "Comments are only listed. They cannot be searched or used in answers yet."
                    ),
                    "default": False,
                },
            },
            "additionalProperties": False,
        },
        source_field="space_keys",
        # Older connections sync every space the account can open and go on without a choice.
        source_optional=True,
        reports_access=True,
        app_console_url="https://developer.atlassian.com/console/myapps/",
        account_link=ProviderAccountLink(
            scopes=("read:confluence-user",),
            # Atlassian keeps one permission per account and app; the newest scopes replace it.
            shares_grant=True,
        ),
        oauth=ProviderOAuthConfig(
            authorization_endpoint="https://auth.atlassian.com/authorize",
            token_endpoint="https://auth.atlassian.com/oauth/token",
            revoke_endpoint="https://auth.atlassian.com/oauth/revoke",
            accessible_resources_endpoint="https://api.atlassian.com/oauth/token/accessible-resources",
            # The body as Atlassian documents it: JSON, and no scope in a refresh.
            token_request_format="json",
            refresh_sends_scope=False,
            default_scopes=(
                "read:confluence-content.all",
                "search:confluence",
                # Names of spaces, and who may view them.
                "read:space:confluence",
                "read:space.permission:confluence",
                # What is above a page, and restrictions of folders.
                "read:content.metadata:confluence",
                "read:folder:confluence",
                # Members of groups, and which accounts are active.
                "read:confluence-groups",
                "read:user:confluence",
                "read:confluence-user",
                "offline_access",
            ),
            required_scopes=("read:confluence-content.all",),
            optional_scopes=(
                "search:confluence",
                "read:space:confluence",
                "read:space.permission:confluence",
                "read:content.metadata:confluence",
                "read:folder:confluence",
                "read:confluence-groups",
                "read:user:confluence",
                "read:confluence-user",
                # Not used; older sign-ins asked for the first three.
                "read:confluence-space.summary",
                "read:confluence-content.summary",
                "readonly:content.attachment:confluence",
                "read:confluence-props",
                "read:confluence-content.permission",
                "offline_access",
            ),
            additional_authorization_params={"audience": "api.atlassian.com", "prompt": "consent"},
        ),
    )


def _google_drive_provider() -> ProviderRegistration:
    return ProviderRegistration(
        key="google_drive",
        display_name="Google Drive",
        capabilities=ProviderCapabilities(
            auth_type=ConnectorAuthType.oauth2,
            capabilities=frozenset(
                {
                    ConnectorCapability.attachments,
                    ConnectorCapability.acls,
                    ConnectorCapability.delta_sync,
                    ConnectorCapability.export_formats,
                    ConnectorCapability.folders,
                    ConnectorCapability.rate_limits,
                    ConnectorCapability.webhooks,
                }
            ),
            rate_limits=(
                ProviderRateLimit(name="drive_api", max_requests=12_000, window_seconds=60),
            ),
            export_formats=(
                ProviderExportFormat(format="text", mime_type="text/plain"),
                ProviderExportFormat(format="pdf", mime_type="application/pdf"),
            ),
            max_page_size=1000,
        ),
        config_schema={
            "type": "object",
            "properties": {
                "folder_ids": {
                    "type": "array",
                    "items": {"type": "string"},
                    "title": "Shared drives and folders",
                    "description": "Sync these shared drives and folders with everything in them.",
                    "default": [],
                },
                "include_shared_drives": {
                    "type": "boolean",
                    "title": "Include shared drives",
                    "description": (
                        "Only for connections without a choice of folders: also sync the files "
                        "of all shared drives the account is a member of."
                    ),
                    "default": False,
                },
            },
            "additionalProperties": False,
        },
        source_field="folder_ids",
        # Older connections sync everything the account can open and go on without a choice.
        source_optional=True,
        reports_access=True,
        app_console_url="https://console.cloud.google.com/apis/credentials",
        oauth=ProviderOAuthConfig(
            authorization_endpoint="https://accounts.google.com/o/oauth2/v2/auth",
            token_endpoint="https://oauth2.googleapis.com/token",
            revoke_endpoint="https://oauth2.googleapis.com/revoke",
            default_scopes=("https://www.googleapis.com/auth/drive.readonly",),
            required_scopes=("https://www.googleapis.com/auth/drive.readonly",),
            optional_scopes=(
                "https://www.googleapis.com/auth/drive.metadata.readonly",
                # Members of groups and of a whole domain; only for a Workspace administrator.
                "https://www.googleapis.com/auth/admin.directory.group.member.readonly",
                "https://www.googleapis.com/auth/admin.directory.user.readonly",
            ),
            additional_authorization_params={
                "access_type": "offline",
                "prompt": "consent",
            },
        ),
    )


def _microsoft_sharepoint_onedrive_provider() -> ProviderRegistration:
    return ProviderRegistration(
        key="microsoft-sharepoint-onedrive",
        display_name="Microsoft SharePoint / OneDrive",
        capabilities=ProviderCapabilities(
            auth_type=ConnectorAuthType.oauth2,
            capabilities=frozenset(
                {
                    ConnectorCapability.acls,
                    ConnectorCapability.delta_sync,
                    ConnectorCapability.deletions,
                    ConnectorCapability.deep_links,
                    ConnectorCapability.files,
                    ConnectorCapability.folders,
                    ConnectorCapability.rate_limits,
                }
            ),
            rate_limits=(
                ProviderRateLimit(name="graph_api", max_requests=10_000, window_seconds=60),
            ),
            export_formats=(
                ProviderExportFormat(format="pdf", mime_type="application/pdf"),
                ProviderExportFormat(format="text", mime_type="text/plain"),
            ),
            max_page_size=200,
            notes=(
                "Connect a Microsoft 365 tenant, choose SharePoint sites, document libraries, "
                "folders, or OneDrive drives, and keep provenance and ACL metadata attached to "
                "every synced file."
            ),
        ),
        config_schema={
            "type": "object",
            "properties": {
                "site_ids": {
                    "type": "array",
                    "items": {"type": "string"},
                    "title": "SharePoint site IDs",
                    "description": "Composite IDs in the form site:<site-id>. Leave blank to discover sources first.",
                    "default": [],
                },
                "drive_ids": {
                    "type": "array",
                    "items": {"type": "string"},
                    "title": "Drive IDs",
                    "description": "Composite IDs in the form drive:<drive-id> for SharePoint libraries or OneDrive drives.",
                    "default": [],
                },
                "folder_ids": {
                    "type": "array",
                    "items": {"type": "string"},
                    "title": "Folder IDs",
                    "description": "Composite IDs in the form folder:<drive-id>:<folder-id> to scope sync to subfolders.",
                    "default": [],
                },
                "allowed_file_types": {
                    "type": "array",
                    "items": {"type": "string"},
                    "title": "Allowed file types",
                    "description": "Allowed MIME types or exports such as application/pdf, application/vnd.openxmlformats-officedocument.wordprocessingml.document, text/plain, or text/markdown.",
                    "default": [],
                },
                "max_file_size_mb": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 10_240,
                    "title": "Max file size (MB)",
                    "description": "Skip downloaded files larger than this limit before ingestion.",
                    "default": 250,
                },
                "permission_import_behavior": {
                    "type": "string",
                    "enum": ["none", "direct"],
                    "title": "Permission import behavior",
                    "description": "Choose whether to import direct SharePoint/OneDrive permissions for ACL-aware citations.",
                    "default": "direct",
                },
            },
            "additionalProperties": False,
        },
        oauth=ProviderOAuthConfig(
            authorization_endpoint="https://login.microsoftonline.com/common/oauth2/v2.0/authorize",
            token_endpoint="https://login.microsoftonline.com/common/oauth2/v2.0/token",
            revoke_endpoint=None,
            default_scopes=(
                "offline_access",
                "Files.Read.All",
                "Sites.Read.All",
            ),
            required_scopes=(
                "Files.Read.All",
                "Sites.Read.All",
            ),
            optional_scopes=("offline_access",),
            additional_authorization_params={
                "prompt": "select_account",
            },
        ),
    )


def _notion_provider() -> ProviderRegistration:
    return ProviderRegistration(
        key="notion",
        display_name="Notion",
        capabilities=ProviderCapabilities(
            auth_type=ConnectorAuthType.oauth2,
            capabilities=frozenset(
                {
                    ConnectorCapability.attachments,
                    ConnectorCapability.comments,
                    ConnectorCapability.delta_sync,
                    ConnectorCapability.deletions,
                    ConnectorCapability.deep_links,
                    ConnectorCapability.folders,
                    ConnectorCapability.rate_limits,
                }
            ),
            rate_limits=(ProviderRateLimit(name="notion_api", max_requests=3, window_seconds=1),),
            max_page_size=100,
            notes=(
                "Reads the Notion pages and databases you choose, with everything below them. "
                "They stay closed for members, because Notion does not say who may open a page. "
                "Before you open this connection to all members: that opens every synced page to "
                "them, also pages that only a few people can open in Notion."
            ),
        ),
        config_schema={
            "type": "object",
            "properties": {
                "page_ids": {
                    "type": "array",
                    "items": {"type": "string"},
                    "title": "Pages and databases",
                    "description": "Sync these pages and databases with everything below them.",
                    "default": [],
                },
                "database_ids": {
                    "type": "array",
                    "items": {"type": "string"},
                    "title": "More database IDs",
                    "description": (
                        "Only for connections from before there was a list to choose from."
                    ),
                    "default": [],
                },
                "include_comments": {
                    "type": "boolean",
                    "title": "Include page comments",
                    "description": (
                        "Comments are only listed. They cannot be searched or used in answers yet."
                    ),
                    "default": False,
                },
                "include_attachments": {
                    "type": "boolean",
                    "title": "Include file attachments",
                    "description": "Files on pages are not read yet. This setting has no effect.",
                    "default": False,
                },
                "max_page_depth": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 10,
                    "title": "Max block depth",
                    "description": "Maximum depth of nested blocks to traverse when rendering page content.",
                    "default": 5,
                },
            },
            "additionalProperties": False,
        },
        source_field="page_ids",
        # Older connections sync everything that is shared with Rudix and go on without a choice.
        source_optional=True,
        # Every item is reported as unknown, which is closed.
        reports_access=True,
        app_console_url="https://app.notion.com/developers/connections",
        oauth=ProviderOAuthConfig(
            authorization_endpoint="https://api.notion.com/v1/oauth/authorize",
            token_endpoint="https://api.notion.com/v1/oauth/token",
            revoke_endpoint="https://api.notion.com/v1/oauth/revoke",
            revoke_style="client_post",
            token_request_format="json",
            refresh_sends_scope=False,
            token_request_headers={"Notion-Version": "2026-12-01"},
            token_metadata_fields={"workspace_id": "workspace_id"},
            # Notion requires HTTP Basic Auth (client_id:secret) for token exchange.
            token_endpoint_auth_method="client_secret_basic",
            default_scopes=(),
            required_scopes=(),
            optional_scopes=(),
            additional_authorization_params={"owner": "user"},
        ),
    )


def _dedupe_scopes(scopes: list[str] | tuple[str, ...]) -> list[str]:
    normalized_scopes: list[str] = []
    for raw_scope in scopes:
        scope = raw_scope.strip()
        if scope and scope not in normalized_scopes:
            normalized_scopes.append(scope)
    return normalized_scopes


default_provider_registry = build_default_provider_registry()
