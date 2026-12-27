"""The sync cursor: where the walk and the change list are. It holds ids and folder paths of
the chosen folders, never file names or text."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

VERSION = 1


@dataclass
class Frame:
    """One folder being listed. ``ref`` is its id, or its path (with a slash) from an event."""

    ref: str
    # With everything below it.
    deep: bool
    offset: int = 0
    total: int | None = None
    # The last folder and file of the page before: one of them must be on the next page.
    last: list[str] = field(default_factory=list)
    restarts: int = 0

    def restart(self) -> None:
        self.offset, self.total, self.last = 0, None, []
        self.restarts += 1


@dataclass
class SyncState:
    config: str
    # Position in Egnyte's list of events: everything after it is still to be read.
    event: int
    # Chosen folder id -> its path, once listed.
    paths: dict[str, str] = field(default_factory=dict)
    pending: list[Frame] = field(default_factory=list)
    done: bool = False
    # Reading events (True) or listing folders. Only in a run for changes.
    reading: bool = False
    event_pages: int = 0
    # Size of the source as the last full pass found it.
    folders: int = 0
    files: int = 0
    removed: int = 0
    # Changes alone cannot show what is gone: the next run must be a full pass.
    stale: bool = False

    def begin_changes(self) -> None:
        self.done, self.reading, self.stale = False, True, False
        self.event_pages, self.removed, self.pending = 0, 0, []

    def to_cursor(self) -> dict[str, Any]:
        # Most waiting folders are only an id, and there can be thousands.
        pending = [
            frame.ref if frame == Frame(frame.ref, deep=True) else asdict(frame)
            for frame in self.pending
        ]
        return {"v": VERSION, **asdict(self), "pending": pending}

    @classmethod
    def from_cursor(cls, cursor: dict[str, Any]) -> SyncState | None:
        """None for an empty cursor or one of another format."""
        if cursor.get("v") != VERSION:
            return None
        values = {key: value for key, value in cursor.items() if key != "v"}
        values["pending"] = [
            Frame(frame, deep=True) if isinstance(frame, str) else Frame(**frame)
            for frame in values["pending"]
        ]
        return cls(**values)
