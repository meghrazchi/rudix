"""The people behind the groups that items name: spaces, user groups, and regular users."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from app.domains.connectors.providers.wrike.access import (
    EVERYONE,
    Directory,
    ids,
    read_directory,
    space_of_group,
    user_group_of,
)
from app.domains.connectors.providers.wrike.client import WrikeClient, WrikeNotFoundError
from app.domains.connectors.providers.wrike.reader import UNREADABLE, read_account
from app.domains.connectors.schemas.access import AccessPrincipal, GroupMembers
from app.domains.connectors.services.provider_adapter import ConnectorContentError
from app.workers.base_task import TransientTaskError

MAX_SUBGROUPS = 200


Groups = dict[str, dict[str, Any]]


async def _group_people(
    client: WrikeClient, group_id: str, directory: Directory, known: Groups
) -> set[str]:
    """A group with its subgroups. A subgroup that cannot be read adds nobody. ``known``: the
    groups read for the same question, because many groups share their subgroups."""
    people: set[str] = set()
    queue = [group_id]
    seen: set[str] = set()
    while queue and len(seen) < MAX_SUBGROUPS:
        current = queue.pop()
        if current in seen:
            continue
        seen.add(current)
        try:
            if current not in known:
                known[current] = await client.one(f"/groups/{current}")
        except UNREADABLE:
            if current == group_id:
                raise
            continue
        people.update(
            entry for entry in ids(known[current].get("memberIds")) if entry in directory.people
        )
        queue += ids(known[current].get("childIds"))
    return people


async def _space_people_or_gone(
    client: WrikeClient, space_id: str, directory: Directory, known: Groups
) -> set[str]:
    try:
        space = await client.one(f"/spaces/{space_id}", {"fields": '["members"]'})
    except WrikeNotFoundError:
        return set()
    members = space.get("members")
    if not isinstance(members, list):
        raise ConnectorContentError("Wrike sent a space without its members")
    people: set[str] = set()
    for member in ids([entry.get("id") for entry in members if isinstance(entry, dict)]):
        if member in directory.groups:
            try:
                people |= await _group_people(client, member, directory, known)
            except UNREADABLE:
                continue
        elif member in directory.people:
            people.add(member)
    return people


async def read_members(client: WrikeClient, group_ids: Sequence[str]) -> list[GroupMembers]:
    """A deleted group has no people; one that cannot be read is left out."""
    account_id = await read_account(client)
    directory = read_directory(await client.entries("/contacts"), account_id)
    answers: list[GroupMembers] = []
    known: Groups = {}
    for group in group_ids:
        try:
            if group == EVERYONE:
                people = {key for key, person in directory.people.items() if person.regular}
            elif (space := space_of_group(group)) is not None:
                people = await _space_people_or_gone(client, space, directory, known)
            elif (user_group := user_group_of(group)) is not None:
                people = await _user_group_or_gone(client, user_group, directory, known)
            else:
                continue
        except UNREADABLE:
            continue
        except TransientTaskError:
            if answers:  # keep what was read, so a removed person loses access now
                return answers
            raise
        members = tuple(
            AccessPrincipal.user(key, directory.people[key].email) for key in sorted(people)
        )
        answers.append(GroupMembers(group_id=group, members=members))
    return answers


async def _user_group_or_gone(
    client: WrikeClient, group: str, directory: Directory, known: Groups
) -> set[str]:
    try:
        return await _group_people(client, group, directory, known)
    except WrikeNotFoundError:
        return set()
