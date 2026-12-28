"""Notices that a library or folder has other readers than in the last sync. No I/O.

Graph reports a changed permission only for the folder itself, not for everything below it. So
the sync remembers who could open the library and those folders that differ from it. When one
of them has other readers, a full pass reads the permissions of all files again.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

# Folders to remember per library, and how many of them one sync asks about again.
MAX_FOLDERS = 500
FOLDERS_PER_SYNC = 10


@dataclass
class AccessWatch:
    root_id: str = ""
    root_mark: str = ""
    marks: dict[str, str] = field(default_factory=dict)
    position: int = 0
    # More folders differ than are remembered: only the weekly full pass sees the others.
    overflow: bool = False

    @classmethod
    def load(cls, stored: Any) -> AccessWatch:
        kept = stored if isinstance(stored, dict) else {}
        return cls(
            root_id=str(kept.get("root_id") or ""),
            root_mark=str(kept.get("root_mark") or ""),
            marks=dict(kept.get("marks") or {}),
            position=int(kept.get("position") or 0),
            overflow=bool(kept.get("overflow")),
        )

    def dump(self) -> dict[str, Any]:
        return {
            "root_id": self.root_id,
            "root_mark": self.root_mark,
            "marks": self.marks,
            "position": self.position,
            "overflow": self.overflow,
        }

    def learn(self, folder_id: str, mark: str, *, is_root: bool) -> None:
        if is_root:
            self.root_id, self.root_mark = folder_id, mark
            self.marks = {key: value for key, value in self.marks.items() if value != mark}
        elif self.root_id and mark == self.root_mark:
            self.marks.pop(folder_id, None)
        elif folder_id in self.marks or len(self.marks) < MAX_FOLDERS:
            self.marks[folder_id] = mark
        else:
            self.overflow = True

    def forget(self, folder_id: str) -> None:
        self.marks.pop(folder_id, None)

    def differs(self, folder_id: str, mark: str, *, is_new: bool) -> bool:
        """The folder was there before, with other readers."""
        if folder_id == self.root_id:
            return mark != self.root_mark
        if folder_id in self.marks:
            return mark != self.marks[folder_id]
        return bool(self.root_id) and not (is_new or self.overflow) and mark != self.root_mark

    def due(self) -> list[str]:
        """The library and the next few folders to ask about; every folder gets its turn."""
        folders = sorted(self.marks)
        start = self.position if self.position < len(folders) else 0
        turn = folders[start : start + FOLDERS_PER_SYNC]
        self.position = start + len(turn)
        return [self.root_id, *turn] if self.root_id else turn
