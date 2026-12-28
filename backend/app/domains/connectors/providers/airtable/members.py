"""The people of the groups that ``access`` names: the collaborators of a base."""

from __future__ import annotations

from collections.abc import Sequence

from app.domains.connectors.providers.airtable.access import base_of_group, collaborators, people
from app.domains.connectors.providers.airtable.client import AirtableClient, AirtableMissingError
from app.domains.connectors.schemas.access import AccessPrincipal, GroupMembers
from app.domains.connectors.services.provider_adapter import (
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
)

Members = dict[str, AccessPrincipal]


async def read_members(client: AirtableClient, group_ids: Sequence[str]) -> list[GroupMembers]:
    """A base that cannot be read is left out; one that no longer exists has no people."""
    known: dict[str, Members] = {}
    result = []
    for group_id in group_ids:
        base_id = base_of_group(group_id)
        members = await _of_base(client, base_id, known) if base_id else None
        if members is not None:
            result.append(GroupMembers(group_id=group_id, members=tuple(members.values())))
    return result


async def _of_base(
    client: AirtableClient, base_id: str, known: dict[str, Members]
) -> Members | None:
    query = {"include[]": "collaborators"}
    try:
        base = await client.get(f"meta/bases/{base_id}", query, base_id=base_id)
    except AirtableMissingError:
        return {}
    except ConnectorPermissionError:
        return None
    listed = collaborators(base)
    if listed is None:
        return None
    individuals, groups = listed
    members = {person.provider_id: person for person in individuals}
    for group in groups:
        if group not in known:
            known[group] = await _of_user_group(client, group)
        members = {**known[group], **members}
    return members


async def _of_user_group(client: AirtableClient, group: str) -> Members:
    """Nobody when the group cannot be read, which needs an Enterprise scope: the people who
    were added themselves keep their access, and nobody gets it by a guess."""
    try:
        answer = await client.get(f"meta/groups/{group}")
    except (AirtableMissingError, ConnectorPermissionError):
        return {}
    listed = answer.get("members")
    if not isinstance(listed, list):
        raise ConnectorProviderUnavailableError("Airtable sent no list of group members.")
    return {person.provider_id: person for person in people(listed)}
