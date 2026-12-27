"""Who can read a repository: Bitbucket's answers as ``ItemAccess`` and group members.

A public repository, with its pull requests, is open to everybody on the internet. For any other
one the readers are sent as "the people of repository X"; Bitbucket names them with their effective
permission, whether it comes from a group, the project, or the workspace.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

from app.domains.connectors.providers.bitbucket.settings import plain_uuid, repository_key
from app.domains.connectors.schemas.access import AccessPrincipal, ItemAccess
from app.domains.connectors.services.provider_adapter import ConnectorContentError

PUBLIC, PEOPLE, UNKNOWN = "public", "people", "unknown"
_GROUP = "repo:"
_CAN_READ = frozenset({"read", "write", "admin"})


def access_mode(repository: Mapping[str, Any], *, readers_readable: bool) -> str:
    """Public only when Bitbucket says so; a missing field is not public."""
    if repository.get("is_private") is False:
        return PUBLIC
    return PEOPLE if readers_readable else UNKNOWN


def parse_group_id(value: str) -> str | None:
    """The repository of a group id."""
    if not value.startswith(_GROUP):
        return None
    try:
        return repository_key(value.removeprefix(_GROUP))
    except ConnectorContentError:
        return None


def item_access(mode: str, key: str) -> ItemAccess:
    if mode == PUBLIC:
        return ItemAccess.public()
    if mode == PEOPLE:
        return ItemAccess.restricted([AccessPrincipal.group(f"{_GROUP}{key}")])
    return ItemAccess.unknown()


def own_account(user: Any) -> str | None:
    """The id readers have, for an active person; apps and teams are other types."""
    if (
        not isinstance(user, dict)
        or user.get("type") != "user"
        or user.get("account_status", "active") != "active"
    ):
        return None
    return plain_uuid(user.get("uuid"))


def readers(permissions: Iterable[Mapping[str, Any]]) -> tuple[AccessPrincipal, ...]:
    """People who may read; apps are left out. No email: Bitbucket does not show it here."""
    found = {
        user_id
        for entry in permissions
        if entry.get("permission") in _CAN_READ and (user_id := own_account(entry.get("user")))
    }
    return tuple(AccessPrincipal.user(user_id) for user_id in sorted(found))
