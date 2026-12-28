"""Workspaces and people: the choice of the admin and the members behind each group id."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from app.domains.connectors.providers.freshservice.access import (
    AGENT_GROUP_PREFIX,
    AGENTS_PREFIX,
    DEPARTMENT_PREFIX,
    REQUESTER_GROUP_PREFIX,
    Space,
)
from app.domains.connectors.providers.freshservice.client import (
    FreshserviceClient,
    FreshserviceFeatureError,
    FreshserviceNotFoundError,
)
from app.domains.connectors.schemas.access import AccessPrincipal, GroupMembers
from app.domains.connectors.sdk.memory import ScopedMemory
from app.domains.connectors.services.provider_adapter import (
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
)

MAX_PAGES = 1000
ADMIN_NEEDED = "The Freshservice API key must belong to an administrator."
WHOLE_DESK = "0"

# id -> (address, departments)
People = dict[int, tuple[str | None, list[int]]]


@dataclass
class Listing:
    """Requesters read so far, kept so that a wait for the rate limit does not start over.

    One run asks for each group once, in several batches. So a finished listing serves the
    further batches, and a group that is asked again means a new run: the list is read anew,
    because the next run must see who has left.
    """

    people: People = field(default_factory=dict)
    next_page: int = 1
    done: bool = False
    served: set[str] = field(default_factory=set)


async def workspaces(client: FreshserviceClient) -> list[dict[str, Any]]:
    """All workspaces; none for an account without them."""
    found: list[dict[str, Any]] = []
    for number in range(1, MAX_PAGES + 1):
        try:
            rows, more = await client.page("/api/v2/workspaces", "workspaces", number)
        except (FreshserviceFeatureError, FreshserviceNotFoundError):
            if number > 1:
                raise
            return []
        found.extend(rows)
        if not more:
            break
    else:
        raise ConnectorProviderUnavailableError("Freshservice has too many workspaces.")
    if any(str(row.get("type")).lower() == "client" for row in found):
        # There the requesters are people of other companies.
        raise ConnectorPermissionError("Freshservice for MSPs is not supported.")
    return found


async def require_admin(client: FreshserviceClient) -> None:
    try:
        await client.page("/api/v2/agents", "agents", 1, 1)
    except ConnectorPermissionError as exc:
        raise ConnectorPermissionError(ADMIN_NEEDED) from exc


async def read_space(client: FreshserviceClient, workspace: int) -> Space:
    """The chosen workspace as it is now. Gone or unclear ends the run: nothing is removed."""
    rows = await workspaces(client)
    if not rows and workspace == 0:
        return Space()
    row = next((row for row in rows if row["id"] == workspace), None)
    if row is None or row.get("state", "active") != "active":
        raise ConnectorPermissionError(
            "The chosen Freshservice workspace is not there any more. Choose it again."
        )
    return Space(
        scope=workspace if len(rows) > 1 else 0, restricted=row.get("restricted") is not False
    )


def _address(value: object) -> str | None:
    return value if isinstance(value, str) and 0 < len(value) <= 320 else None


def person(user_id: int, address: object) -> AccessPrincipal:
    return AccessPrincipal.user(str(user_id), _address(address))


async def active_agents(client: FreshserviceClient) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    for number in range(1, MAX_PAGES + 1):
        rows, more = await client.page(
            "/api/v2/agents", "agents", number, params={"active": "true"}
        )
        found.extend(row for row in rows if row.get("active") is True)
        if not more:
            return found
    raise ConnectorProviderUnavailableError("Freshservice has too many agents.")


def _in_space(agent: dict[str, Any], scope: int) -> bool:
    spaces = agent.get("workspace_ids")
    return scope == 0 or (isinstance(spaces, list) and scope in spaces)


def _numbers(value: object) -> list[int]:
    return [entry for entry in value if type(entry) is int] if isinstance(value, list) else []


async def active_requesters(
    client: FreshserviceClient,
    memory: ScopedMemory[Listing],
    credential: dict[str, Any],
    asked: set[str],
) -> People:
    listing = memory.get(credential, "requesters")
    if listing is None or listing.served & asked:
        listing = Listing()
    while not listing.done:
        if listing.next_page > MAX_PAGES:
            raise ConnectorProviderUnavailableError("Freshservice has too many requesters.")
        rows, more = await client.page(
            "/api/v2/requesters", "requesters", listing.next_page, params={"active": "true"}
        )
        for row in rows:
            if row.get("active") is True and row.get("is_agent") is not True:
                listing.people[row["id"]] = (
                    _address(row.get("primary_email")),
                    _numbers(row.get("department_ids")),
                )
        listing.next_page += 1
        listing.done = not more
        memory.put(credential, "requesters", listing)
    listing.served |= asked
    return listing.people


async def _requester_group(client: FreshserviceClient, number: int) -> list[int]:
    found: list[int] = []
    for page in range(1, MAX_PAGES + 1):
        rows, more = await client.page(
            f"/api/v2/requester_groups/{number}/members", "requesters", page
        )
        found.extend(row["id"] for row in rows)
        if not more:
            return found
    raise ConnectorProviderUnavailableError("A Freshservice requester group is too large.")


def _ids(group_id: str, prefix: str, parts: int = 1) -> list[int] | None:
    values = group_id.removeprefix(prefix).split(":")
    if not group_id.startswith(prefix) or len(values) != parts:
        return None
    return [int(value) for value in values] if all(v.isdecimal() for v in values) else None


async def group_members(
    client: FreshserviceClient,
    group_ids: Sequence[str],
    memory: ScopedMemory[Listing],
    credential: dict[str, Any],
) -> list[GroupMembers]:
    """A deleted group has no members; one that cannot be read is left out."""
    agents: list[dict[str, Any]] | None = None
    if any(value.startswith((AGENTS_PREFIX, AGENT_GROUP_PREFIX)) for value in group_ids):
        try:
            agents = await active_agents(client)
        except ConnectorPermissionError:
            agents = None
    requesters: People | None = None
    of_requesters = {
        value
        for value in group_ids
        if value.startswith((DEPARTMENT_PREFIX, REQUESTER_GROUP_PREFIX))
    }
    if of_requesters:
        try:
            requesters = await active_requesters(client, memory, credential, of_requesters)
        except ConnectorPermissionError:
            requesters = None
    result: list[GroupMembers] = []
    for group_id in group_ids:
        members: list[AccessPrincipal] | None = None
        if agents is not None and (ids := _ids(group_id, AGENTS_PREFIX)):
            members = [
                person(row["id"], row.get("email")) for row in agents if _in_space(row, ids[0])
            ]
        elif agents is not None and (ids := _ids(group_id, AGENT_GROUP_PREFIX, 2)):
            members = [
                person(row["id"], row.get("email"))
                for row in agents
                if _in_space(row, ids[0]) and ids[1] in _numbers(row.get("member_of"))
            ]
        elif requesters is not None and (ids := _ids(group_id, DEPARTMENT_PREFIX)):
            members = [
                person(user_id, address)
                for user_id, (address, departments) in requesters.items()
                if ids[0] in departments
            ]
        elif requesters is not None and (ids := _ids(group_id, REQUESTER_GROUP_PREFIX)):
            try:
                found = await _requester_group(client, ids[0])
            except FreshserviceNotFoundError:
                found = []
            except ConnectorPermissionError:
                continue
            members = [
                person(value, requesters[value][0]) for value in found if value in requesters
            ]
        if members is not None:
            result.append(GroupMembers(group_id=group_id, members=tuple(members)))
    return result
