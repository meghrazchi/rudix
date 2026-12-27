"""The people of the groups that ``access`` names: teams, closed workspaces, and everybody."""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from typing import Any

from app.domains.connectors.providers.monday.access import (
    EVERYONE,
    TEAM_PREFIX,
    WORKSPACE_PREFIX,
    people,
    teams,
)
from app.domains.connectors.providers.monday.client import MondayClient
from app.domains.connectors.providers.monday.config import ID_PATTERN
from app.domains.connectors.providers.monday.normalizer import rows
from app.domains.connectors.providers.monday.queries import (
    EVERYONE as EVERYBODY,
)
from app.domains.connectors.providers.monday.queries import (
    PEOPLE_PER_PAGE,
    TEAM_PEOPLE,
    WORKSPACE_PEOPLE,
    Query,
)
from app.domains.connectors.schemas.access import AccessPrincipal, GroupMembers
from app.domains.connectors.services.provider_adapter import (
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
)

MAX_PAGES = 100
_PEOPLE = ("owners_subscribers", "users_subscribers")
_TEAMS = ("team_owners_subscribers", "teams_subscribers")

Members = dict[str, AccessPrincipal]


async def read_members(client: MondayClient, group_ids: Sequence[str]) -> list[GroupMembers]:
    """A group that cannot be read is left out; one that no longer exists has no members."""
    directory = _Directory(client)
    result = []
    for group_id in group_ids:
        try:
            members = await directory.group(group_id)
        except ConnectorPermissionError:
            continue
        if members is not None:
            result.append(GroupMembers(group_id=group_id, members=tuple(members.values())))
    return result


class _Directory:
    def __init__(self, client: MondayClient) -> None:
        self._client = client
        self._known: dict[str, Members] = {}

    async def group(self, group_id: str) -> Members | None:
        if group_id in self._known:
            return self._known[group_id]
        prefix, _, number = group_id.partition(":")
        if group_id == EVERYONE:
            members = await self._everybody()
        elif re.fullmatch(ID_PATTERN, number) is None:
            return None
        elif f"{prefix}:" == TEAM_PREFIX:
            members = await self._team(number)
        elif f"{prefix}:" == WORKSPACE_PREFIX:
            members = await self._workspace(number)
        else:
            return None
        self._known[group_id] = members
        return members

    async def _pages(
        self, query: Query, read: Callable[[dict[str, Any]], list[list[Any]]], **variables: Any
    ) -> list[list[Any]]:
        """The lists of every page; a page with only short lists is the last one."""
        found: list[list[Any]] = []
        for page in range(1, MAX_PAGES + 1):
            lists = read(await self._client.ask(query, page=page, **variables))
            found += lists
            if all(len(entries) < PEOPLE_PER_PAGE for entries in lists):
                return found
        raise ConnectorProviderUnavailableError("monday.com lists too many members of a group.")

    async def _everybody(self) -> Members:
        pages = await self._pages(EVERYBODY, lambda data: [_entries(data, "users")])
        return _by_id(pages)

    async def _team(self, team_id: str) -> Members:
        def read(data: dict[str, Any]) -> list[list[Any]]:
            return [_entries(team, "users") for team in rows(data, "teams")]

        return _by_id(await self._pages(TEAM_PEOPLE, read, ids=[team_id]))

    async def _workspace(self, workspace_id: str) -> Members:
        team_ids: set[str] = set()

        def read(data: dict[str, Any]) -> list[list[Any]]:
            lists = []
            for workspace in rows(data, "workspaces"):
                lists += [_entries(workspace, name) for name in _PEOPLE]
                for name in _TEAMS:
                    listed = _entries(workspace, name)
                    team_ids.update(team.provider_id for team in teams(listed))
                    # Counts for the end of the list, holds no people.
                    lists.append([None] * len(listed))
            return lists

        members = _by_id(await self._pages(WORKSPACE_PEOPLE, read, ids=[workspace_id]))
        for team_id in sorted(team_ids):
            members |= await self.group(team_id) or {}
        return members


def _entries(data: dict[str, Any], name: str) -> list[Any]:
    rows(data, name)  # raises when the list is missing: half a group would look complete
    entries: list[Any] = data[name]
    return entries


def _by_id(pages: list[list[Any]]) -> Members:
    return {person.provider_id: person for entries in pages for person in people(entries)}
