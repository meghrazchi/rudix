"""Keeps the text of just-listed threads until the sync engine asks for it.

The engine asks for each changed thread's text right after the page, inside its database
transaction. Without this, every thread would cost two more calls to a channel that Microsoft
limits to one call per second, and a refused call would lose the thread's text. The key holds
a digest of the access token, so one connection can never get another one's text. Entries
leave when read or when newer ones push them out.
"""

from __future__ import annotations

import hashlib
from collections import OrderedDict

_MAX_ENTRIES = 200
_MAX_TEXT_LENGTH = 100_000


class ThreadTextCache:
    def __init__(self) -> None:
        self._entries: OrderedDict[tuple[str, str], tuple[str, str]] = OrderedDict()

    @staticmethod
    def _key(access_token: str, item_id: str) -> tuple[str, str]:
        return hashlib.sha256(access_token.encode()).hexdigest(), item_id

    def put(self, access_token: str, item_id: str, rendered: tuple[str, str]) -> None:
        key = self._key(access_token, item_id)
        self._entries.pop(key, None)
        if len(rendered[1]) > _MAX_TEXT_LENGTH:
            return
        self._entries[key] = rendered
        if len(self._entries) > _MAX_ENTRIES:
            self._entries.popitem(last=False)

    def pop(self, access_token: str, item_id: str) -> tuple[str, str] | None:
        return self._entries.pop(self._key(access_token, item_id), None)
