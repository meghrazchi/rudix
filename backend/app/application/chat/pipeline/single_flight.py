"""One generation for identical questions asked at the same time (token efficiency).

The answer cache only helps once an answer is stored: two users (or a double click) asking
the same question within the few seconds of a run pay for it twice. After a cache miss the
run that comes first leads; a run with the same key in the same process waits for it (at
most ``CHAT_ANSWER_SINGLE_FLIGHT_WAIT_SECONDS``, less under a run deadline) and reads the cache once more. The key is the
answer cache key under the organization and its cache version, so only a run that would have
been served the stored answer a moment later waits: same organization, access, scope,
settings, and question. A leader whose answer is not cacheable, fails, or takes too long
costs the follower the wait, nothing else; the leader ends the wait as soon as it knows.

In-process on purpose: no lock to expire, no state to clean up after a crash. Across
processes identical questions are still answered once per process.
"""

from __future__ import annotations

import asyncio
from collections.abc import Hashable
from typing import Any

# (event loop, organization, version, answer key) -> set when the leading run has ended.
_FLIGHTS: dict[Hashable, asyncio.Event] = {}


def _key(organization_id: Any, version: int, exact_key: str) -> Hashable:
    return (id(asyncio.get_running_loop()), str(organization_id), version, exact_key)


class Flight:
    """The lead of one key; ``release`` wakes the runs that wait (safe to call twice)."""

    def __init__(self, key: Hashable) -> None:
        self._key = key
        self._done = asyncio.Event()
        _FLIGHTS[key] = self._done

    def release(self) -> None:
        if _FLIGHTS.get(self._key) is self._done:
            del _FLIGHTS[self._key]
        self._done.set()


def lead(organization_id: Any, version: int, exact_key: str) -> Flight | None:
    """The lead of the key, or ``None`` when another run already has it."""
    key = _key(organization_id, version, exact_key)
    return None if key in _FLIGHTS else Flight(key)


async def wait_for_leader(
    organization_id: Any, version: int, exact_key: str, *, timeout_seconds: float
) -> bool:
    """Wait for the leading run to end; ``False`` when it took too long."""
    done = _FLIGHTS.get(_key(organization_id, version, exact_key))
    if done is None:
        return True
    try:
        async with asyncio.timeout(timeout_seconds):
            await done.wait()
    except TimeoutError:
        return False
    return True
