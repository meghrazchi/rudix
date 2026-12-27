"""Ends a listing that has no end: a cursor that comes back, or pages without anything new.

The hashes of the last cursors find a short circle at once. A longer one, or cursors that
change without leading anywhere, bring only items this run has already seen and end at
``CONNECTOR_SYNC_MAX_IDLE_PAGES``. Both are kept with the checkpoint, so a resumed run goes on
counting, and take the same space for ten pages and for a million.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Any

from app.core.config import settings
from app.domains.connectors.services.sync.errors import SyncStoppedError

_REMEMBERED = 50


def cursor_hash(cursor: dict) -> str:
    text = json.dumps(cursor, sort_keys=True, default=str)
    return hashlib.sha256(text.encode()).hexdigest()[:16]


@dataclass(frozen=True)
class PagingWatch:
    cursors: tuple[str, ...] = ()
    idle_pages: int = 0

    @classmethod
    def load(cls, stored: dict[str, Any] | None) -> PagingWatch:
        value = stored or {}
        return cls(tuple(value.get("cursors") or ()), int(value.get("idle_pages") or 0))

    def dump(self) -> dict[str, Any]:
        return {"cursors": list(self.cursors), "idle_pages": self.idle_pages}

    def after_page(self, *, fetched: dict, following: dict, brought_news: bool) -> PagingWatch:
        """The watch after a page that has a next one; raises when the listing goes nowhere."""
        cursors = (*self.cursors, cursor_hash(fetched))
        if cursor_hash(following) in cursors:
            raise SyncStoppedError(
                "paging_loop",
                "The source sent the same page again and again. Nothing was removed.",
            )
        idle = 0 if brought_news else self.idle_pages + 1
        if idle > settings.connector_sync_max_idle_pages:
            raise SyncStoppedError(
                "paging_loop",
                f"The source sent {idle} pages in a row without a new item. Nothing was removed.",
            )
        return PagingWatch(cursors[-_REMEMBERED:], idle)
