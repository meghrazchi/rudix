"""Linear teams to ``ItemAccess``, and who belongs to a team. Pure functions.

Everything is read through teams, so items name team groups and nothing else. Whether a team is
public is decided when its people are read, at the end of every run: a team that becomes private
closes without touching its items. In doubt a person is left out.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

from app.domains.connectors.schemas.access import AccessPrincipal, ItemAccess

TEAM_PREFIX = "team:"


def _id(value: object) -> str | None:
    found = value.get("id") if isinstance(value, Mapping) else None
    return found if isinstance(found, str) and found else None


def _project_teams(project: object) -> set[str]:
    """Teams of a project that the connection can see. Reading it needs any one of them."""
    teams = project.get("teams") if isinstance(project, Mapping) else None
    nodes = teams.get("nodes") if isinstance(teams, Mapping) else None
    return {team for node in nodes or [] if (team := _id(node))}


def teams_of(kind: str, node: Mapping[str, Any]) -> set[str]:
    """The teams an item belongs to; empty when it hangs on something else."""
    if kind == "project":
        return _project_teams(node)
    if team := _id(node.get("team")):
        return {team}
    if kind == "document":
        issue = node.get("issue")
        if isinstance(issue, Mapping):
            return {team} if (team := _id(issue.get("team"))) else set()
        return _project_teams(node.get("project"))
    return set()


def item_access(kind: str, node: Mapping[str, Any]) -> ItemAccess:
    teams = teams_of(kind, node)
    # A personal document has no general access: only its owner and named people open it.
    if not teams or (kind == "document" and not node.get("generalAccess")):
        return ItemAccess.unknown()
    return ItemAccess.restricted(AccessPrincipal.group(f"{TEAM_PREFIX}{team}") for team in teams)


def is_public(team: Mapping[str, Any]) -> bool:
    """``restricted`` (inside a private parent team) and unknown values are not public."""
    return team.get("visibility") == "public"


def people(users: Iterable[Mapping[str, Any]], *, whole_workspace: bool) -> list[AccessPrincipal]:
    """Active persons. Guests read only teams they belong to, public or not.

    Linear confirms an address before it can be used, by login link or by the sign-in service.
    """
    found = []
    for user in users:
        if user.get("active") is not True or user.get("app") is not False:
            continue
        if whole_workspace and user.get("guest") is not False:
            continue
        email = user.get("email")
        usable = isinstance(email, str) and "@" in email and len(email) <= 320
        found.append(AccessPrincipal.user(str(user["id"]), email if usable else None))
    return found
