"""Agents and groups: the people behind the access of articles and tickets."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from typing import Any

from app.domains.connectors.providers.freshdesk.access import (
    AGENTS_GROUP,
    GLOBAL_SCOPE,
    NO_GROUP,
    TICKET_GROUP_PREFIX,
    is_agent,
    person,
    reads_group,
)
from app.domains.connectors.providers.freshdesk.client import (
    FreshdeskClient,
    FreshdeskNotFoundError,
)
from app.domains.connectors.providers.freshdesk.config import Settings
from app.domains.connectors.schemas.access import AccessPrincipal, GroupMembers
from app.domains.connectors.services.provider_adapter import ConnectorPermissionError

ADMIN_NEEDED = "The Freshdesk API key must belong to an administrator."


async def require_admin(client: FreshdeskClient, settings: Settings) -> None:
    """Only an administrator may list agents, and only global access reads every ticket."""
    me = await client.record("/api/v2/agents/me")
    try:
        await client.page("/api/v2/agents", 1, 1)
    except ConnectorPermissionError as exc:
        raise ConnectorPermissionError(ADMIN_NEEDED) from exc
    if settings.include_tickets and me.get("ticket_scope") != GLOBAL_SCOPE:
        raise ConnectorPermissionError(
            "To sync tickets, the owner of the Freshdesk API key needs global ticket access."
        )


async def responders(
    client: FreshdeskClient, ids: Iterable[object]
) -> dict[object, AccessPrincipal]:
    """The assigned agents. Somebody who cannot be read gets no access of their own."""
    found: dict[object, AccessPrincipal] = {}
    for agent_id in sorted({value for value in ids if type(value) is int}):
        try:
            user = await client.record(f"/api/v2/agents/{agent_id}")
        except FreshdeskNotFoundError:
            continue
        if is_agent(user) and user.get("id") == agent_id:
            found[agent_id] = person(user)
    return found


async def group_members(client: FreshdeskClient, group_ids: Sequence[str]) -> list[GroupMembers]:
    """A deleted group has no members; one that cannot be read is left out."""
    agents: list[dict[str, Any]] = []
    try:
        async for rows in client.pages("/api/v2/agents"):
            agents.extend(row for row in rows if is_agent(row))
    except ConnectorPermissionError:
        return []
    result: list[GroupMembers] = []
    for group_id in group_ids:
        name = group_id.removeprefix(TICKET_GROUP_PREFIX)
        if group_id == AGENTS_GROUP:
            users = agents
        elif group_id == f"{TICKET_GROUP_PREFIX}{NO_GROUP}":
            users = [user for user in agents if reads_group(user, ())]
        elif group_id.startswith(TICKET_GROUP_PREFIX) and name.isdecimal():
            try:
                members = (await client.record(f"/api/v2/groups/{int(name)}")).get("agent_ids")
            except FreshdeskNotFoundError:
                result.append(GroupMembers(group_id=group_id))
                continue
            except ConnectorPermissionError:
                continue
            if not isinstance(members, list):
                continue
            users = [user for user in agents if reads_group(user, members)]
        else:
            continue
        people = tuple(person(user) for user in users)
        result.append(GroupMembers(group_id=group_id, members=people))
    return result
