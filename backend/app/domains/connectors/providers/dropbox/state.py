"""The sync cursor, including the index that makes path-only deletions exact.

Dropbox reports a deletion as a path, a deleted folder as one path for everything below
it, and Rudix removes items by id. The cursor therefore keeps ``id -> path`` for every
item sent. Path segments are stored hashed, so the cursor holds no file or folder names.
"""

from __future__ import annotations

import base64
import hashlib
import json
import zlib
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any
from uuid import uuid4

from app.domains.connectors.services.provider_adapter import ConnectorPermissionError

VERSION = 1
MAX_ITEMS = 50_000
WALK = "walk"
CHANGES = "changes"
DONE = "done"


def path_key(path_lower: str) -> str:
    return "/".join(
        hashlib.sha256(segment.encode()).hexdigest()[:12]
        for segment in path_lower.strip("/").split("/")
    )


def _prefixes(key: str) -> Iterable[str]:
    parts = key.split("/")
    return ("/".join(parts[:end]) for end in range(1, len(parts) + 1))


class Index:
    """Live items by id, and the ids at or below each path."""

    def __init__(self, items: dict[str, str]) -> None:
        self.items: dict[str, str] = {}
        self._below: dict[str, set[str]] = {}
        for item_id, key in items.items():
            self.put(item_id, key)

    def put(self, item_id: str, key: str) -> None:
        self.discard(item_id)
        if len(self.items) >= MAX_ITEMS:
            raise ConnectorPermissionError(
                "The chosen Dropbox folders hold too many items; choose smaller folders"
            )
        self.items[item_id] = key
        for prefix in _prefixes(key):
            self._below.setdefault(prefix, set()).add(item_id)

    def discard(self, item_id: str) -> bool:
        key = self.items.pop(item_id, None)
        if key is None:
            return False
        for prefix in _prefixes(key):
            self._below[prefix].discard(item_id)
        return True

    def at_or_below(self, key: str) -> set[str]:
        return set(self._below.get(key, ()))

    def at(self, key: str) -> set[str]:
        return {item for item in self._below.get(key, ()) if self.items[item] == key}


@dataclass
class SyncState:
    config: str
    roots: int
    namespace: str | None = None
    shared_folders: str = ""
    phase: str = WALK
    # True for the engine's full pass, where a missing folder is an error.
    full: bool = True
    epoch: str = field(default_factory=lambda: uuid4().hex)
    root: int = 0
    cursors: list[str | None] = field(default_factory=list)
    resets: int = 0
    index: Index = field(default_factory=lambda: Index({}))
    # Ids sent before and not seen since: reported as deleted when the run has read all.
    gone: set[str] = field(default_factory=set)
    # Shared folder id, and file id with own members, to the digest of its readers.
    scopes: dict[str, str] = field(default_factory=dict)
    files: dict[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.cursors = self.cursors or [None] * self.roots

    def remove(self, item_ids: Iterable[str]) -> None:
        for item_id in item_ids:
            if self.index.discard(item_id):
                self.gone.add(item_id)
            self.files.pop(item_id, None)

    def keep(self, item_id: str, key: str) -> None:
        self.index.put(item_id, key)
        self.gone.discard(item_id)

    def restart(self, *, roots: int) -> None:
        """Read everything again; what is not seen this time counts as deleted."""
        self.gone |= set(self.index.items)
        self.index = Index({})
        self.scopes, self.files = {}, {}
        self.phase, self.epoch = WALK, uuid4().hex
        self.roots, self.root, self.cursors = roots, 0, [None] * roots

    def to_cursor(self) -> dict[str, Any]:
        data = [self.index.items, sorted(self.gone), self.scopes, self.files]
        packed = zlib.compress(json.dumps(data, separators=(",", ":")).encode())
        return {
            "v": VERSION,
            "config": self.config,
            "namespace": self.namespace,
            "shared_folders": self.shared_folders,
            "phase": self.phase,
            "full": self.full,
            "epoch": self.epoch,
            "root": self.root,
            "cursors": list(self.cursors),
            "resets": self.resets,
            "data": base64.b64encode(packed).decode(),
        }

    @classmethod
    def from_cursor(cls, cursor: dict[str, Any]) -> SyncState | None:
        """None for an empty cursor or one of another format."""
        if cursor.get("v") != VERSION:
            return None
        items, gone, scopes, files = json.loads(zlib.decompress(base64.b64decode(cursor["data"])))
        return cls(
            config=cursor["config"],
            roots=len(cursor["cursors"]),
            namespace=cursor["namespace"],
            shared_folders=cursor["shared_folders"],
            phase=cursor["phase"],
            full=cursor["full"],
            epoch=cursor["epoch"],
            root=cursor["root"],
            cursors=list(cursor["cursors"]),
            resets=cursor["resets"],
            index=Index(items),
            gone=set(gone),
            scopes=scopes,
            files=files,
        )
