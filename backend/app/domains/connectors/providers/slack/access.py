"""Who can read a channel.

Every item names its channel as a group. The people of that group are read at the end of each
run, so a channel that turns private, or a person who leaves, closes all of its documents at
once, also those that are too old for a change run to read again.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from app.domains.connectors.providers.slack.directory import Directory
from app.domains.connectors.schemas.access import AccessPrincipal, GroupMembers, ItemAccess


def is_direct_message(channel: dict[str, Any]) -> bool:
    return bool(channel.get("is_im") or channel.get("is_mpim"))


def is_private(channel: dict[str, Any]) -> bool:
    """True unless Slack says clearly that the channel is public."""
    return channel.get("is_private") is not False or bool(channel.get("is_group"))


def channel_access(channel_id: str) -> ItemAccess:
    return ItemAccess.restricted([AccessPrincipal.group(channel_id)])


def channel_readers(
    channel_id: str, *, private: bool, member_ids: Iterable[str], directory: Directory
) -> GroupMembers:
    """Private: its members. Public: full members of the workspace, and guests who are in it.

    Only active people of the connected workspace count. Members from other organizations
    (Slack Connect) are left out, so their addresses can never match a Rudix account.
    """
    inside = set(member_ids)
    return GroupMembers(
        group_id=channel_id,
        members=tuple(
            AccessPrincipal.user(person.id, person.email)
            for _, person in sorted(directory.people.items())
            if person.reader and (person.id in inside or not (private or person.guest))
        ),
    )


def own_account(answer: dict[str, Any], *, team_id: str | None) -> str | None:
    """The member id of the account that signed in, only in the connected workspace."""
    user_id = answer.get("https://slack.com/user_id")
    if not team_id or answer.get("https://slack.com/team_id") != team_id:
        return None
    return user_id if isinstance(user_id, str) and user_id else None
