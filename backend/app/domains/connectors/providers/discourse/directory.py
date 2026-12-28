"""The people of the forum and of its groups.

Only administrators see e-mail addresses. They are read to match Rudix members and are kept
nowhere else. A person counts only as long as the account is active: not suspended, pending,
staged or a system account.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from app.domains.connectors.providers.discourse.access import (
    ADMINS,
    MODERATORS,
    STAFF,
    TRUST_LEVEL_0,
    TRUST_LEVEL_4,
    group_id,
    members_group_id,
)
from app.domains.connectors.providers.discourse.client import (
    DiscourseClient,
    DiscourseNotFoundError,
)
from app.domains.connectors.providers.discourse.config import Account
from app.domains.connectors.schemas.access import AccessPrincipal, GroupMembers
from app.domains.connectors.sdk.memory import ScopedMemory
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
)

MAX_USER_PAGES = 2000
MEMBERS_PER_REQUEST = 1000
MAX_MEMBER_PAGES = 200


@dataclass
class Directory:
    """Read page by page; kept in memory so that a limit does not start it again."""

    people: dict[int, dict[str, Any]] = field(default_factory=dict)
    page: int = 1
    complete: bool = False


def is_active(row: dict[str, Any]) -> bool:
    return (
        row["id"] > 0
        and row.get("active") is True
        and row.get("staged") is not True
        and row.get("approved") is not False
        and not row.get("suspended_at")
        and not row.get("suspended_till")
    )


def person(row: dict[str, Any]) -> AccessPrincipal:
    email = row.get("email")
    good = isinstance(email, str) and "@" in email and len(email) <= 320
    return AccessPrincipal.user(str(row["id"]), email if good else None)


async def _read_directory(
    client: DiscourseClient,
    account: Account,
    credential: dict,
    memory: ScopedMemory[Directory],
) -> Directory:
    directory = memory.get(credential, account.site) or Directory()
    while not directory.complete:
        rows = await client.array(
            "/admin/users/list/active.json",
            [
                ("show_emails", "true"),
                ("order", "created"),
                ("asc", "true"),
                ("page", directory.page),
            ],
        )
        if not all(isinstance(row, dict) and type(row.get("id")) is int for row in rows):
            raise ConnectorProviderUnavailableError("The Discourse answer is not a user list.")
        if not rows and not directory.people:
            # The API user is in the list, so an empty one is a fault, not an empty forum.
            raise ConnectorProviderUnavailableError("Discourse lists no users.")
        fresh = [row for row in rows if row["id"] not in directory.people]
        directory.people.update({row["id"]: row for row in fresh})
        if not rows:
            directory.complete = True
        elif not fresh or directory.page >= MAX_USER_PAGES:
            raise ConnectorProviderUnavailableError("The list of users does not end.")
        directory.page += 1
        memory.put(credential, account.site, directory)
    return directory


def _automatic(number: int, people: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """An automatic group follows from the accounts; a missing field gives nothing."""
    if number == ADMINS:
        return [row for row in people if row.get("admin") is True]
    if number == MODERATORS:
        return [row for row in people if row.get("moderator") is True]
    if number == STAFF:
        return [row for row in people if row.get("admin") is True or row.get("moderator") is True]
    if number == TRUST_LEVEL_0:
        return people
    level = number - TRUST_LEVEL_0
    return [
        row for row in people if type(row.get("trust_level")) is int and row["trust_level"] >= level
    ]


async def _custom_member_ids(client: DiscourseClient, number: int) -> set[int]:
    """The members of a group made by the customer. A deleted group has none."""
    try:
        data = await client.get(f"/groups/by-id/{number}.json")
        group = data.get("group")
        if not isinstance(group, dict) or group.get("id") != number:
            raise ConnectorContentError("The group could not be read.")
        name = str(group.get("name") or "")
        if not name.replace("_", "").replace("-", "").replace(".", "").isalnum():
            raise ConnectorContentError("The group has an unusable name.")
        found: set[int] = set()
        for page in range(MAX_MEMBER_PAGES):
            data = await client.get(
                f"/groups/{name}/members.json",
                [("limit", MEMBERS_PER_REQUEST), ("offset", page * MEMBERS_PER_REQUEST)],
            )
            rows, meta = data.get("members"), data.get("meta")
            total = meta.get("total") if isinstance(meta, dict) else None
            if not isinstance(rows, list) or type(total) is not int:
                raise ConnectorContentError("The group members could not be read.")
            found |= {row["id"] for row in rows if isinstance(row, dict) and "id" in row}
            if not rows or (page + 1) * MEMBERS_PER_REQUEST >= total:
                return found
    except DiscourseNotFoundError:
        return set()
    raise ConnectorContentError("The group has too many members.")


async def read_groups(
    client: DiscourseClient,
    account: Account,
    group_ids: Sequence[str],
    credential: dict,
    memory: ScopedMemory[Directory],
) -> list[GroupMembers]:
    directory = await _read_directory(client, account, credential, memory)
    people = [row for row in directory.people.values() if is_active(row)]
    prefix = group_id(account.site, 0)[:-1]
    result = []
    for name in group_ids:
        if name == members_group_id(account.site):
            chosen = people
        elif name.startswith(prefix) and name.removeprefix(prefix).isdecimal():
            number = int(name.removeprefix(prefix))
            if number in (ADMINS, MODERATORS, STAFF) or TRUST_LEVEL_0 <= number <= TRUST_LEVEL_4:
                chosen = _automatic(number, people)
            elif number < TRUST_LEVEL_0:
                chosen = []
            else:
                try:
                    ids = await _custom_member_ids(client, number)
                except (ConnectorPermissionError, ConnectorContentError):
                    continue  # unreadable: the stored members stay, then expire
                chosen = [row for row in people if row["id"] in ids]
        else:
            chosen = []  # a group of a forum that is not connected any more
        members = tuple(person(row) for row in sorted(chosen, key=lambda row: row["id"]))
        result.append(GroupMembers(group_id=name, members=members))
    memory.pop(credential, account.site)
    return result
