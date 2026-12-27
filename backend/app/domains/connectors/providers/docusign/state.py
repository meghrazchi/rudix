"""The sync cursor. It holds ids and times, never subjects, names, or addresses."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta
from typing import Any

from app.domains.connectors.providers.docusign.normalizer import envelope_id_of, timestamp

VERSION = 1
# Time spans overlap, as DocuSign recommends, so that nothing falls between two runs.
OVERLAP = timedelta(minutes=30)
MAX_RECENT = 2000


@dataclass
class SyncState:
    # Person, account, and settings the cursor was made with.
    origin: str
    started_at: str
    # Lower end of the span a delta reads; empty in a full pass.
    since: str = ""
    start: int = 0
    done: bool = False
    # Envelopes read lately, so that the overlap does not poll them again, and those of this run.
    known: list[str] = field(default_factory=list)
    recent: list[str] = field(default_factory=list)

    @property
    def started(self) -> datetime:
        return datetime.fromisoformat(self.started_at)

    def next_run(self, now: datetime) -> SyncState:
        return SyncState(
            origin=self.origin,
            started_at=now.isoformat(),
            since=(self.started - OVERLAP).isoformat(),
            known=self.recent,
        )

    def note(self, envelope: Mapping[str, Any]) -> None:
        """Remember an envelope that the next run will be shown again."""
        changed = timestamp(envelope.get("statusChangedDateTime"))
        if changed >= self.started - OVERLAP and len(self.recent) < MAX_RECENT:
            self.recent.append(_mark(envelope))

    def was_read(self, envelope: Mapping[str, Any]) -> bool:
        return _mark(envelope) in self.known

    def advance(self, following: int | None) -> None:
        self.start = following or 0
        self.done = following is None

    def to_cursor(self) -> dict[str, Any]:
        return {"v": VERSION, **asdict(self)}

    @classmethod
    def from_cursor(cls, cursor: Mapping[str, Any]) -> SyncState | None:
        """None for an empty cursor or one of another format."""
        if cursor.get("v") != VERSION:
            return None
        return cls(**{key: value for key, value in cursor.items() if key != "v"})


def _mark(envelope: Mapping[str, Any]) -> str:
    return f"{envelope_id_of(envelope)}@{envelope.get('statusChangedDateTime')}"
