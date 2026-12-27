"""Which items belong to the chosen teams, and reading them with all of their text."""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from app.domains.connectors.providers.linear.access import teams_of
from app.domains.connectors.providers.linear.client import LinearClient, Node, page_of
from app.domains.connectors.providers.linear.config import Settings
from app.domains.connectors.providers.linear.normalizer import Document, Scope, build
from app.domains.connectors.providers.linear.queries import Query

# With their nested lists these cost about 2,000 to 4,000 of the 10,000 points a query may have.
ITEMS_PER_CALL = 25
ENTRIES_PER_CALL = 250
# The newest 775 comments of an issue (or updates of a project) become part of its text.
MAX_MORE_CALLS = 3


@dataclass(frozen=True)
class Kind:
    name: str
    root: str
    listing: Query
    changes: Query
    # The nested list that belongs to the text, and the query for the rest of it.
    entries: str = ""
    more: Query | None = None


KINDS = {
    kind.name: kind
    for kind in (
        Kind(
            "issue", "issues", Query.ISSUES, Query.CHANGED_ISSUES, "comments", Query.ISSUE_COMMENTS
        ),
        Kind(
            "project",
            "projects",
            Query.PROJECTS,
            Query.CHANGED_PROJECTS,
            "projectUpdates",
            Query.PROJECT_UPDATES,
        ),
        Kind("document", "documents", Query.DOCUMENTS, Query.CHANGED_DOCUMENTS),
    )
}


def chosen_filter(kind: Kind, team_ids: Sequence[str]) -> dict[str, Any]:
    """Everything of the chosen teams."""
    team = {"id": {"in": list(team_ids)}}
    project = {"accessibleTeams": {"some": team}}
    if kind.name == "issue":
        return {"team": team}
    if kind.name == "project":
        return project
    return {"or": [{"team": team}, {"project": project}, {"issue": {"team": team}}]}


def changed_filter(kind: Kind, since: str) -> dict[str, Any]:
    """Everything touched since then, in any team, so that items moved away are noticed.

    A document counts as touched together with its project or issue: their teams decide who
    reads it.
    """
    touched = {"updatedAt": {"gte": since}}
    if kind.name == "issue":
        return {"or": [touched, {"archivedAt": {"gte": since}}, {"comments": {"some": touched}}]}
    if kind.name == "project":
        return {"or": [touched, {"projectUpdates": {"some": touched}}]}
    return {"or": [touched, {"project": touched}, {"issue": touched}]}


def in_scope(kind: Kind, node: Mapping[str, Any], settings: Settings) -> bool:
    if node.get("trashed") is True or (node.get("archivedAt") and not settings.include_archived):
        return False
    return not teams_of(kind.name, node).isdisjoint(settings.team_ids)


async def _entries(client: LinearClient, kind: Kind, node: Node) -> list[Node]:
    if kind.more is None:
        return []
    found, after = page_of(node.get(kind.entries))
    for _ in range(MAX_MORE_CALLS):
        if after is None:
            break
        variables = {"id": node["id"], "first": ENTRIES_PER_CALL, "after": after}
        data = await client.run(kind.more, variables)
        owners = (data.get(kind.root) or {}).get("nodes") or [{}]
        more, after = page_of(owners[0].get(kind.entries), after)
        found.extend(more)
    return found


async def load(
    client: LinearClient, scope: Scope, settings: Settings, kind: Kind, nodes: Sequence[Node]
) -> list[Document]:
    """Listed items with their text, without those outside of what is chosen."""
    return [
        build(scope, kind.name, node, await _entries(client, kind, node))
        for node in nodes
        if in_scope(kind, node, settings)
    ]


async def load_by_id(
    client: LinearClient, scope: Scope, settings: Settings, kind: Kind, ids: Collection[str]
) -> list[Document]:
    """The items that still exist, can be opened, and are chosen."""
    wanted = list(ids)
    found: list[Document] = []
    for start in range(0, len(wanted), ITEMS_PER_CALL):
        nodes, _ = await client.page(
            kind.listing,
            kind.root,
            {
                "filter": {"id": {"in": wanted[start : start + ITEMS_PER_CALL]}},
                "first": ITEMS_PER_CALL,
                "includeArchived": True,
            },
        )
        found += await load(client, scope, settings, kind, nodes)
    return found
