"""What the catalog knows about the Jira connector. No I/O, no adapter import."""

from __future__ import annotations

from app.domains.connectors.schemas.connectors import (
    ProviderCapabilities,
    ProviderOAuthConfig,
    ProviderRateLimit,
    ProviderRegistration,
)
from app.models.enums import ConnectorAuthType, ConnectorCapability

DEFAULT_HISTORY_MONTHS = 12
MAX_HISTORY_MONTHS = 120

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
            "name. Sign in as a Jira administrator, or nobody else can find the issues: "
            "only administrators can read who may see a project."
        ),
    ),
    config_schema={
        "type": "object",
        "properties": {
            "project_keys": {
                "type": "array",
                "items": {"type": "string"},
                "minItems": 1,
                "title": "Project keys",
                "description": "Keys of the Jira projects to sync, for example ABC.",
            },
            "jira_site": {
                "type": "string",
                "format": "uri",
                "title": "Jira site",
                "description": (
                    "Address of the Jira site. Needed only when the sign-in covers several sites."
                ),
            },
            "jql_filter": {
                "type": "string",
                "title": "JQL filter",
                "description": (
                    "Narrows the chosen projects, for example: issuetype != Sub-task. "
                    "It cannot add projects. Leave out ORDER BY."
                ),
            },
            "include_attachments": {
                "type": "boolean",
                "title": "Include attachments",
                "description": "Also sync PDF, Word, text, CSV, and JSON files of the issues.",
            },
            "history_months": {
                "type": "integer",
                "minimum": 1,
                "maximum": MAX_HISTORY_MONTHS,
                "title": "History in months",
                "description": (
                    "Sync issues changed in this many months. "
                    f"Leave blank for {DEFAULT_HISTORY_MONTHS}."
                ),
            },
        },
        "required": ["project_keys"],
        "additionalProperties": False,
    },
    oauth=ProviderOAuthConfig(
        authorization_endpoint="https://auth.atlassian.com/authorize",
        token_endpoint="https://auth.atlassian.com/oauth/token",
        revoke_endpoint="https://auth.atlassian.com/oauth/token/revoke",
        accessible_resources_endpoint="https://api.atlassian.com/oauth/token/accessible-resources",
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
