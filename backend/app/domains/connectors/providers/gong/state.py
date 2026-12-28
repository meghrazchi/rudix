"""The sync cursor: a position in the calendar and the ids of the recent calls.

Gong has no change log. A change run lists the calls of the last two weeks and compares them
with those of the run before. About once a day it asks for a full pass, which lists the whole
history. No titles, people, or text are in here.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from app.domains.connectors.sdk.deletions import is_too_much_missing

VERSION = 1
# An expired page cursor costs the pages of one window, not the whole history.
WINDOW = timedelta(days=30)
RECENT = timedelta(days=14)
FULL_PASS_EVERY = timedelta(hours=24)
# With more recent calls than this, deletions are left to the full pass.
MAX_TRACKED = 3000


def iso(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


@dataclass
class SyncState:
    # The company, workspace, and settings that are read.
    scope: str
    first: str
    # The end of the window that is read now; it moves back to ``first``.
    last: str
    # Only calls from this day on are remembered.
    recent_day: str
    # When the last full pass began.
    full_pass_at: str
    token: str | None = None
    resets: int = 0
    done: bool = False
    # Call id to the day of the call; None when there are too many.
    seen: dict[str, str] | None = field(default_factory=dict)
    known: dict[str, str] | None = field(default_factory=dict)

    @classmethod
    def whole(cls, scope: str, now: datetime, months: int) -> SyncState:
        return cls(
            scope=scope,
            first=iso(now - timedelta(days=round(months * 30.44))),
            last=iso(now),
            recent_day=iso(now - RECENT)[:10],
            full_pass_at=iso(now),
        )

    def recent(self, now: datetime) -> SyncState:
        """The next change run after the finished run ``self``."""
        first = iso(now - RECENT)
        return SyncState(
            scope=self.scope,
            first=first,
            last=iso(now),
            recent_day=first[:10],
            full_pass_at=self.full_pass_at,
            known=self.seen,
        )

    def window(self) -> tuple[str, str]:
        return max(iso(datetime.fromisoformat(self.last) - WINDOW), self.first), self.last

    def advance(self, token: str | None) -> None:
        self.token = token
        if token is None:
            self.last, self.resets = self.window()[0], 0
            self.done = self.last <= self.first

    def remember(self, days: Mapping[str, str]) -> None:
        if self.seen is None:
            return
        self.seen.update({call: day for call, day in days.items() if day >= self.recent_day})
        if len(self.seen) > MAX_TRACKED:
            self.seen = None

    def take_gone(self) -> tuple[list[str], bool]:
        """Calls that are not there any more, and whether a full pass must look instead.

        Calls of the first day are left to the full pass: they may only have become too old for
        the list."""
        known, self.known = self.known, {}
        if known is None or self.seen is None:
            return [], False
        asked = {call for call, day in known.items() if day > self.recent_day}
        gone = sorted(asked - self.seen.keys())
        if is_too_much_missing(len(gone), len(asked)):
            return [], True
        return gone, False

    def full_pass_is_due(self, now: datetime) -> bool:
        return now - datetime.fromisoformat(self.full_pass_at) >= FULL_PASS_EVERY

    def to_cursor(self) -> dict[str, Any]:
        return {"v": VERSION, **asdict(self)}

    @classmethod
    def from_cursor(cls, cursor: Mapping[str, Any]) -> SyncState | None:
        """None for an empty cursor or one of another format."""
        if cursor.get("v") != VERSION:
            return None
        return cls(**{key: value for key, value in cursor.items() if key != "v"})
