"""Every GraphQL request this connector can send. All of them only read.

Values travel as variables, never inside the text. Linear refuses a query above 10,000 points:
0.1 per field and 1 per object, times ``first`` for lists. The page sizes below stay far under
that, and a test adds the points up.
"""

from __future__ import annotations

from enum import Enum

_PAGE = "pageInfo { hasNextPage endCursor }"
_COMMENT = "id body createdAt user { name } botActor { name } externalUser { name }"
_UPDATE = "id body health createdAt user { name }"
_PROJECT_TEAMS = "teams(first: 50) { nodes { id } }"
_ISSUE_SCOPE = "id archivedAt trashed team { id }"
_PROJECT_SCOPE = f"id archivedAt trashed {_PROJECT_TEAMS}"
_DOCUMENT_SCOPE = (
    "id archivedAt trashed generalAccess team { id } issue { id team { id } } "
    f"project {{ id {_PROJECT_TEAMS} }}"
)


def _listing(name: str, root: str, filter_type: str, fields: str) -> str:
    # Ordered by creation, which never changes: ordered by update time, an item edited while the
    # list is read would jump to a page that was already passed.
    return (
        f"query {name}($filter: {filter_type}, $first: Int!, $after: String, "
        "$includeArchived: Boolean!) { "
        f"{root}(filter: $filter, first: $first, after: $after, orderBy: createdAt, "
        f"includeArchived: $includeArchived) {{ nodes {{ {fields} }} {_PAGE} }} }}"
    )


class Query(Enum):
    TEAMS = (
        "query Teams($filter: TeamFilter, $first: Int!, $after: String) { "
        "teams(filter: $filter, first: $first, after: $after, orderBy: createdAt) "
        f"{{ nodes {{ id name key visibility }} {_PAGE} }} }}"
    )
    TEAM_MEMBERS = (
        "query TeamMembers($ids: [ID!], $teams: Int!, $first: Int!, $after: String) { "
        "teams(filter: { id: { in: $ids } }, first: $teams) { nodes { id visibility "
        "members(first: $first, after: $after, orderBy: createdAt) "
        f"{{ nodes {{ id email active app }} {_PAGE} }} }} }} }}"
    )
    USERS = (
        "query Users($first: Int!, $after: String) { "
        "users(first: $first, after: $after, orderBy: createdAt) "
        f"{{ nodes {{ id email active app guest }} {_PAGE} }} }}"
    )
    ISSUES = _listing(
        "Issues",
        "issues",
        "IssueFilter",
        f"{_ISSUE_SCOPE} identifier title description url updatedAt priorityLabel "
        "state { name } assignee { name } project { name } labels(first: 20) { nodes { name } } "
        f"comments(first: 25, orderBy: createdAt) {{ nodes {{ {_COMMENT} }} {_PAGE} }}",
    )
    ISSUE_COMMENTS = (
        "query IssueComments($id: ID!, $first: Int!, $after: String) { "
        "issues(filter: { id: { eq: $id } }, first: 1, includeArchived: true) { nodes { id "
        "comments(first: $first, after: $after, orderBy: createdAt) "
        f"{{ nodes {{ {_COMMENT} }} {_PAGE} }} }} }} }}"
    )
    PROJECTS = _listing(
        "Projects",
        "projects",
        "ProjectFilter",
        f"{_PROJECT_SCOPE} name description content url updatedAt "
        "status { name } lead { name } startDate targetDate "
        f"projectUpdates(first: 25, orderBy: createdAt) {{ nodes {{ {_UPDATE} }} {_PAGE} }}",
    )
    PROJECT_UPDATES = (
        "query ProjectUpdates($id: ID!, $first: Int!, $after: String) { "
        "projects(filter: { id: { eq: $id } }, first: 1, includeArchived: true) { nodes { id "
        "projectUpdates(first: $first, after: $after, orderBy: createdAt) "
        f"{{ nodes {{ {_UPDATE} }} {_PAGE} }} }} }} }}"
    )
    DOCUMENTS = _listing(
        "Documents",
        "documents",
        "DocumentFilter",
        f"{_DOCUMENT_SCOPE} title content url updatedAt",
    )
    # Changes are found without any text: they also name items of teams nobody chose.
    CHANGED_ISSUES = _listing("ChangedIssues", "issues", "IssueFilter", _ISSUE_SCOPE)
    CHANGED_PROJECTS = _listing("ChangedProjects", "projects", "ProjectFilter", _PROJECT_SCOPE)
    CHANGED_DOCUMENTS = _listing("ChangedDocuments", "documents", "DocumentFilter", _DOCUMENT_SCOPE)
