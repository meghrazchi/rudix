"""Who can read a repository: GitHub's answers as ``ItemAccess`` and group members."""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from typing import Any

from app.domains.connectors.schemas.access import AccessPrincipal, ItemAccess, ItemAccessMode

_GROUP = re.compile(r"repo:([0-9]+):([^:]+/[^:]+)")


def is_public(repository: Mapping[str, Any]) -> bool:
    """Both fields must say so. ``internal`` (enterprise) repositories are not public."""
    return repository.get("private") is False and repository.get("visibility") == "public"


def group_id(repository_id: int, name: str) -> str:
    """The readers of a repository. The number tells a new repository of the same name apart."""
    return f"repo:{repository_id}:{name}"


def parse_group_id(value: str) -> tuple[int, str] | None:
    match = _GROUP.fullmatch(value)
    return (int(match[1]), match[2]) if match else None


def item_access(mode: str, repository_id: int, name: str) -> ItemAccess:
    if mode == ItemAccessMode.public_in_source:
        return ItemAccess.public()
    if mode == ItemAccessMode.restricted:
        return ItemAccess.restricted([AccessPrincipal.group(group_id(repository_id, name))])
    return ItemAccess.unknown()


def readers(collaborators: Iterable[Mapping[str, Any]]) -> tuple[AccessPrincipal, ...]:
    """People who may read. No email: GitHub does not say that a shown address is verified."""
    people: dict[int, AccessPrincipal] = {}
    for person in collaborators:
        permissions = person.get("permissions")
        user_id = person.get("id")
        if (
            isinstance(user_id, int)
            and person.get("type") == "User"
            and isinstance(permissions, dict)
            and permissions.get("pull") is True
        ):
            people[user_id] = AccessPrincipal.user(str(user_id))
    return tuple(people[key] for key in sorted(people))


def own_account(user: Mapping[str, Any]) -> str | None:
    """The id readers have, for a person; apps and organizations are other types."""
    user_id = user.get("id")
    if user.get("type") != "User" or type(user_id) is not int or user_id <= 0:
        return None
    return str(user_id)
