"""Reads teams and the people who can open them."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from app.domains.connectors.providers.linear.access import TEAM_PREFIX, is_public, people
from app.domains.connectors.providers.linear.client import LinearClient, Node, page_of
from app.domains.connectors.providers.linear.queries import Query
from app.domains.connectors.schemas.access import AccessPrincipal, GroupMembers
from app.domains.connectors.services.provider_adapter import ConnectorProviderUnavailableError

TEAMS_PER_CALL = 20
MEMBERS_PER_TEAM = 100
LIST_PAGE = 250
MAX_LIST_PAGES = 400


async def visible_teams(client: LinearClient, team_ids: Sequence[str]) -> list[str]:
    """Those of the teams that exist and that the connection can open."""
    nodes, _ = await client.page(
        Query.TEAMS, "teams", {"filter": {"id": {"in": list(team_ids)}}, "first": LIST_PAGE}
    )
    return sorted(node["id"] for node in nodes)


async def _all_users(client: LinearClient) -> list[Node]:
    users: list[Node] = []
    after: str | None = None
    for _ in range(MAX_LIST_PAGES):
        nodes, after = await client.page(Query.USERS, "users", {"first": LIST_PAGE, "after": after})
        users.extend(nodes)
        if after is None:
            return users
    raise ConnectorProviderUnavailableError("Linear has more people than supported")


async def _members(client: LinearClient, team: Node) -> list[Node]:
    """The members in the first answer, then the rest of a large team."""
    users, after = page_of(team.get("members"))
    for _ in range(MAX_LIST_PAGES):
        if after is None:
            return users
        variables: dict[str, Any] = {"ids": [team["id"]], "teams": 1, "first": LIST_PAGE}
        data = await client.run(Query.TEAM_MEMBERS, {**variables, "after": after})
        found = (data.get("teams") or {}).get("nodes") or [{}]
        more, after = page_of(found[0].get("members"), after)
        users.extend(more)
    raise ConnectorProviderUnavailableError("Linear team has more members than supported")


async def team_groups(client: LinearClient, group_ids: Sequence[str]) -> list[GroupMembers]:
    """People of each team group. A team that is gone or hidden from us has nobody."""
    groups = {g: g.removeprefix(TEAM_PREFIX) for g in group_ids if g.startswith(TEAM_PREFIX)}
    wanted = list(groups.values())
    teams: dict[str, Node] = {}
    for start in range(0, len(wanted), TEAMS_PER_CALL):
        ids = wanted[start : start + TEAMS_PER_CALL]
        data = await client.run(
            Query.TEAM_MEMBERS, {"ids": ids, "teams": TEAMS_PER_CALL, "first": MEMBERS_PER_TEAM}
        )
        nodes = (data.get("teams") or {}).get("nodes")
        if not isinstance(nodes, list):
            raise ConnectorProviderUnavailableError("Linear sent an incomplete page")
        teams.update({node["id"]: node for node in nodes})
    everyone: list[AccessPrincipal] = []
    if any(is_public(team) for team in teams.values()):
        everyone = people(await _all_users(client), whole_workspace=True)
    result = []
    for group_id, team_id in groups.items():
        readers: dict[str, AccessPrincipal] = {}
        if team := teams.get(team_id):
            members = people(await _members(client, team), whole_workspace=False)
            readers = {p.provider_id: p for p in (*members, *(everyone if is_public(team) else []))}
        result.append(GroupMembers(group_id=group_id, members=tuple(readers.values())))
    return result
