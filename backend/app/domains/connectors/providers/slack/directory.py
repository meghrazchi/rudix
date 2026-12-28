"""The people of the connected workspace: names for the text, readers for access."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from app.domains.connectors.providers.slack.client import (
    SlackClient,
    bad_answer,
    next_cursor,
    rows,
)

_PAGE = 900  # Slack wants fewer than 1000; large pages keep users.list under its limit.


@dataclass(frozen=True)
class Person:
    id: str
    name: str
    # An active human of this workspace. False for bots, deactivated people, people of other
    # workspaces (Slack Connect), and people who never signed in.
    reader: bool
    guest: bool
    # Only for readers, and only when Slack confirmed the address.
    email: str | None


def read_person(raw: Any, team_id: str) -> Person | None:
    if not isinstance(raw, dict) or not isinstance(raw.get("id"), str) or not raw["id"]:
        return None
    profile = raw.get("profile")
    if not isinstance(profile, dict):
        profile = {}
    names = (profile.get("real_name"), raw.get("real_name"), raw.get("name"))
    name = next((" ".join(n.split()) for n in names if isinstance(n, str) and n.strip()), "")
    grid = raw.get("enterprise_user")
    teams = grid.get("teams") if isinstance(grid, dict) else None
    at_home = raw.get("team_id") == team_id or (isinstance(teams, list) and team_id in teams)
    outside = raw.get("is_stranger") or raw.get("is_external") or raw.get("is_invited_user")
    machine = raw.get("is_bot") or raw["id"] == "USLACKBOT"
    reader = bool(at_home and raw.get("deleted") is False and not outside and not machine)
    email = profile.get("email")
    confirmed = reader and raw.get("is_email_confirmed") is True and isinstance(email, str)
    return Person(
        id=raw["id"],
        name=name or raw["id"],
        reader=reader,
        # Without these fields nobody counts as a full member.
        guest=not (raw.get("is_restricted") is False and raw.get("is_ultra_restricted") is False),
        email=email if confirmed else None,
    )


@dataclass
class Directory:
    """Loads page by page and continues where a rate limit stopped it."""

    team_id: str
    people: dict[str, Person] = field(default_factory=dict)
    complete: bool = False
    _cursor: str | None = None
    _used: set[str] = field(default_factory=set)

    async def load(self, client: SlackClient) -> None:
        while not self.complete:
            data = await client.call("users.list", limit=_PAGE, cursor=self._cursor)
            for raw in rows("users.list", data, "members"):
                person = read_person(raw, self.team_id)
                if person is not None:
                    self.people[person.id] = person
            cursor = next_cursor(data)
            if cursor is not None and cursor in self._used:
                raise bad_answer("users.list", "the paging cursor repeats")
            self._used.add(cursor or "")
            self._cursor = cursor
            self.complete = cursor is None

    def name(self, user_id: str) -> str:
        person = self.people.get(user_id)
        return person.name if person else f"Slack user {user_id}"
