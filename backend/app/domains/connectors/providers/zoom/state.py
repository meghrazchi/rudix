"""The sync cursor: a position in the calendar and the ids of the meetings that were seen.

Zoom has no change log. A run lists the whole history, a few requests for one person, and what
the last run saw but this one did not is gone. No titles, people, or text are in here.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import asdict, dataclass, field
from datetime import date, timedelta
from typing import Any

from app.domains.connectors.sdk.deletions import is_too_much_missing

VERSION = 1
# Zoom accepts a range of up to a month.
WINDOW_DAYS = 28
# With more meetings than this, deletions are left to full passes.
MAX_TRACKED = 3000


@dataclass
class SyncState:
    # The settings and the Zoom account that are read.
    scope: str
    first_day: str
    last_day: str
    # Windows back from ``last_day``.
    window: int = 0
    token: str | None = None
    resets: int = 0
    done: bool = False
    seen: list[str] = field(default_factory=list)
    known: list[str] = field(default_factory=list)
    # Some seen meetings are not in ``seen`` or ``known``.
    stale: bool = False

    @classmethod
    def start(cls, scope: str, today: date, months: int) -> SyncState:
        first = today - timedelta(days=round(months * 30.44))
        return cls(scope=scope, first_day=first.isoformat(), last_day=today.isoformat())

    def range(self) -> tuple[str, str]:
        """Neighbours share a day: Zoom does not say whether the last one is included."""
        last = date.fromisoformat(self.last_day) - timedelta(days=self.window * WINDOW_DAYS)
        first = max(last - timedelta(days=WINDOW_DAYS), date.fromisoformat(self.first_day))
        return first.isoformat(), last.isoformat()

    def advance(self, token: str | None) -> None:
        self.token = token
        if token is None:
            self.done = self.range()[0] <= self.first_day
            self.window += 1

    def remember(self, ids: Iterable[str]) -> None:
        self.seen = sorted({*self.seen, *ids})
        if len(self.seen) > MAX_TRACKED:
            self.seen, self.stale = [], True

    def follow(self, earlier: SyncState | None) -> None:
        """Compare with what an earlier run saw; without one, nothing is known."""
        if earlier is None:
            self.stale = True
            return
        self.known = sorted({*earlier.seen, *earlier.known})
        self.stale = earlier.stale

    def take_gone(self) -> list[str]:
        """Meetings that are gone; none when the lists are not complete, or miss far too much."""
        gone = [] if self.stale else sorted(set(self.known) - set(self.seen))
        if is_too_much_missing(len(gone), len(self.known)):
            gone, self.stale = [], True
        self.known = []
        return gone

    def to_cursor(self) -> dict[str, Any]:
        return {"v": VERSION, **asdict(self)}

    @classmethod
    def from_cursor(cls, cursor: dict[str, Any]) -> SyncState | None:
        """None for an empty cursor or one of another format."""
        if cursor.get("v") != VERSION:
            return None
        return cls(**{key: value for key, value in cursor.items() if key != "v"})
