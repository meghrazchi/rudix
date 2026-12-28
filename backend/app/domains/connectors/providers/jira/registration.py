"""What the catalog knows about the Jira connector. No I/O, no adapter import."""

from __future__ import annotations

from app.domains.connectors.schemas.account_link import ProviderAccountLink
from app.domains.connectors.schemas.connectors import (
    ProviderCapabilities,
    ProviderOAuthConfig,
    ProviderRateLimit,
    ProviderRegistration,
)
from app.models.enums import ConnectorAuthType, ConnectorCapability

DEFAULT_HISTORY_MONTHS = 12
MAX_HISTORY_MONTHS = 120
MAX_PROJECTS = 50
MAX_FILTER_LENGTH = 2000

REGISTRATION = ProviderRegistration(
    key="jira",
    display_name="Jira",
    capabilities=ProviderCapabilities(
        auth_type=ConnectorAuthType.oauth2,
        capabilities=frozenset(
            {
                ConnectorCapability.attachments,
                ConnectorCapability.comments,
                ConnectorCapability.acls,
                ConnectorCapability.delta_sync,
                ConnectorCapability.deep_links,
                ConnectorCapability.rate_limits,
            }
        ),
        # The per-second limit of a Free site; paid sites allow more.
        rate_limits=(ProviderRateLimit(name="rest_api", max_requests=25, window_seconds=1),),
        max_page_size=100,
        notes=(
            "Reads issues with their comments, and attachments if chosen, of the projects you "
            "choose. Sign in as a Jira administrator, or nobody else can find the issues: "
            "only administrators can read who may see a project."
        ),
    ),
    source_field="project_keys",
    app_console_url="https://developer.atlassian.com/console/myapps/",
    config_schema={
        "type": "object",
        "properties": {
            "project_keys": {
                "type": "array",
                "items": {"type": "string"},
                "minItems": 1,
                "maxItems": MAX_PROJECTS,
                "title": "Projects",
                "description": "The Jira projects to sync. All must be on the same Jira site.",
            },
            "include_attachments": {
                "type": "boolean",
                "default": False,
                "title": "Include attached files",
                "description": "Also sync PDF, Word, text, CSV, and JSON files of the issues.",
            },
            "history_months": {
                "type": "integer",
                "minimum": 1,
                "maximum": MAX_HISTORY_MONTHS,
                "default": DEFAULT_HISTORY_MONTHS,
                "title": "How many months back",
                "description": "Issues that did not change in this time are left out.",
            },
            "jql_filter": {
                "type": "string",
                "maxLength": MAX_FILTER_LENGTH,
                "default": "",
                "title": "Only issues that match",
                "description": "A Jira search (JQL) without ORDER BY, such as issuetype = Bug.",
            },
        },
        "required": ["project_keys"],
        "additionalProperties": False,
    },
    account_link=ProviderAccountLink(
        scopes=("read:jira-user",),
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
            "read:jira-work",
            "read:jira-user",
            # Members of groups. The classic scope for this call can also change Jira.
            "read:group:jira",
            "read:user:jira",
            "read:avatar:jira",
            # Members of issue security levels, for the same reason.
            "read:issue-security-level:jira",
            "read:project-role:jira",
            "read:field:jira",
            "offline_access",
        ),
        required_scopes=("read:jira-work",),
        optional_scopes=(
            "read:jira-user",
            "read:group:jira",
            "read:user:jira",
            "read:avatar:jira",
            "read:issue-security-level:jira",
            "read:project-role:jira",
            "read:field:jira",
            "offline_access",
        ),
        additional_authorization_params={"audience": "api.atlassian.com", "prompt": "consent"},
    ),
)
