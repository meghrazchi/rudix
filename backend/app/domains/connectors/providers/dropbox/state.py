"""The sync cursor. It holds Dropbox cursors and digests, never names or item text.

Dropbox reports a deletion only as a path, and a deleted folder as one path for everything
below it, while Rudix removes items by id. So a deletion (like anything else that changes
alone cannot show) asks the engine for a full pass, which removes what it no longer sees.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any
from uuid import uuid4

VERSION = 2


@dataclass
class SyncState:
    config: str
    namespace: str | None = None
    # Marks the shared-folder members read in memory during one run.
    epoch: str = field(default_factory=lambda: uuid4().hex)
    shared_folders: str = ""
    # One Dropbox cursor per chosen folder; None until it was listed.
    cursors: list[str | None] = field(default_factory=list)
    root: int = 0
    done: bool = False
    resets: int = 0
    # Something may have vanished: the run after this one must be a full pass.
    stale: bool = False
    # Shared folder id, and file id with own members, to the digest of its readers.
    scopes: dict[str, str] = field(default_factory=dict)
    files: dict[str, str] = field(default_factory=dict)

    def restart(self, *, roots: int) -> None:
        """List every folder again from the start."""
        self.shared_folders, self.scopes, self.files = "", {}, {}
        self.root, self.cursors, self.done = 0, [None] * roots, False
        self.epoch, self.stale = uuid4().hex, True

    def to_cursor(self) -> dict[str, Any]:
        return {"v": VERSION, **asdict(self)}

    @classmethod
    def from_cursor(cls, cursor: dict[str, Any]) -> SyncState | None:
        """None for an empty cursor or one of another format."""
        if cursor.get("v") != VERSION:
            return None
        return cls(**{key: value for key, value in cursor.items() if key != "v"})
