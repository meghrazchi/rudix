"""Reads transcripts in small batches: the company has 10,000 requests a day for everything.

The first transcript of a page brings those of the next calls of that page along. Text and
readers come together, the readers last, so a call that was closed in between is noticed. All of
it is short-lived memory of one connection; what is not there is read again.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Sequence
from typing import Any

from app.domains.connectors.providers.gong.access import call_access
from app.domains.connectors.providers.gong.client import GongClient, GongNotFoundError
from app.domains.connectors.providers.gong.normalizer import call_id, document_text
from app.domains.connectors.sdk.memory import ScopedMemory
from app.domains.connectors.services.provider_adapter import ConnectorContentError, Download

_TRIES = 3
# Of a call without a transcript, or of one Gong has not finished.
_NOTHING = (None,)
Entry = tuple[Download | None]


class TranscriptLibrary:
    def __init__(self) -> None:
        self._next: ScopedMemory[tuple[str, ...]] = ScopedMemory(
            max_entries=20_000, ttl_seconds=3600
        )
        self._ready: ScopedMemory[Entry] = ScopedMemory(max_entries=100, ttl_seconds=300)

    def listed(self, credential: dict[str, Any], ids: Sequence[str], batch: int) -> None:
        """These calls may be asked for next. What was read before they were listed is old."""
        for position, call in enumerate(ids):
            self._ready.pop(credential, call)
            self._next.put(credential, call, tuple(ids[position : position + batch]))

    async def read(
        self, client: GongClient, credential: dict[str, Any], workspace: str, call: str
    ) -> Download | None:
        """The document of a call; None when it has no transcript yet."""
        if entry := self._ready.pop(credential, call):
            return entry[0]
        batch = tuple(
            other
            for other in self._next.get(credential, call) or (call,)
            if self._ready.get(credential, other) is None
        )
        for other in batch:
            # Brought along once; whatever is forgotten before it is used is then read alone.
            self._next.pop(credential, other)
        for ids in dict.fromkeys((batch, (call,))):
            found = await _fetch(client, workspace, ids)
            for other, entry in found.items():
                if other != call:
                    self._ready.put(credential, other, entry)
            if call in found:
                return found[call][0]
        raise ConnectorContentError("Gong does not hand out this transcript.")


async def _fetch(client: GongClient, workspace: str, ids: Sequence[str]) -> dict[str, Entry]:
    """What could be learned about ``ids``; a call that is left out has to be asked for alone."""
    spoken, silent = await _by_id(client.transcripts, ids)
    transcripts = {str(row.get("callId")): row for row in spoken}
    calls, gone = await _by_id(client.calls, [i for i in ids if i in transcripts])
    found: dict[str, Entry] = dict.fromkeys(silent | gone, _NOTHING)
    for call in calls:
        if (name := call_id(call)) in transcripts:
            text = document_text(call, transcripts[name])
            access = call_access(call, workspace)
            found[name] = (
                Download(text.encode(), "transcript.txt", "text/plain", access) if text else None,
            )
    return found


async def _by_id(
    fetch: Callable[[Sequence[str]], Awaitable[list[dict[str, Any]]]], ids: Sequence[str]
) -> tuple[list[dict[str, Any]], set[str]]:
    """The answer for ``ids`` and those Gong does not have. One missing call makes Gong refuse
    all of them, but it names the missing ones, so the others are asked for again."""
    missing: set[str] = set()
    for _ in range(_TRIES):
        left = [i for i in ids if i not in missing]
        if not left:
            break
        try:
            return await fetch(left), missing
        except GongNotFoundError as exc:
            named = exc.named(left) or (set(left) if len(left) == 1 else set())
            if not named:
                break
            missing |= named
        except ConnectorContentError:
            break  # too much for one answer
    return [], missing
