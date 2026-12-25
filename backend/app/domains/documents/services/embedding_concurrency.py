"""Bounded concurrency and a shared provider pause for embedding batches (R06-06).

``AdaptiveLimit`` bounds the provider requests of one service (one worker process), whatever
number of batches or documents asks for them, and backs off when the provider refuses some.
"""

from __future__ import annotations

import asyncio
import time
from collections import deque
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager, suppress

# A provider asking for a longer pause than this is capped; the retry loop's own backoff
# and attempt limit still apply afterwards.
MAX_PAUSE_SECONDS = 60.0


class ProviderPauseGate:
    """Every batch waits here before calling the provider.

    A ``ProviderQuotaExceededError`` carrying a retry-after pauses all batches that share
    the gate until that deadline, instead of each batch hitting the limit on its own. The
    gate keeps a monotonic deadline rather than an ``asyncio.Event`` because the service
    that owns it outlives event loops (worker loop, test loops); waiting is a plain
    ``asyncio.sleep`` on whichever loop is running.
    """

    def __init__(self, *, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._resume_at = 0.0
        self.pauses = 0

    def pause(self, seconds: float) -> float:
        """Pause for ``seconds`` (capped); returns the applied pause."""
        applied = max(0.0, min(float(seconds), MAX_PAUSE_SECONDS))
        self._resume_at = max(self._resume_at, self._clock() + applied)
        self.pauses += 1
        return applied

    def remaining(self) -> float:
        return max(0.0, self._resume_at - self._clock())

    async def wait(self) -> None:
        while (delay := self.remaining()) > 0:
            await asyncio.sleep(delay)


class AdaptiveLimit:
    """At most ``limit`` holders at once; additive increase, multiplicative decrease.

    ``limited()`` (the provider answered with a rate limit) halves the limit, down to 1;
    each run of ``limit`` successes raises it by 1, up to ``maximum``. Waiters are served in
    order. Holds no event loop state between runs, because the service outlives loops.
    """

    def __init__(self, maximum: int) -> None:
        self.maximum = max(1, maximum)
        self.limit = self.maximum
        self._active = 0
        self._successes = 0
        self._waiters: deque[asyncio.Future[None]] = deque()

    def limited(self) -> None:
        self.limit = max(1, self.limit // 2)
        self._successes = 0

    def succeeded(self) -> None:
        self._successes += 1
        if self._successes >= self.limit and self.limit < self.maximum:
            self.limit += 1
            self._successes = 0

    @asynccontextmanager
    async def slot(self) -> AsyncIterator[None]:
        await self._acquire()
        try:
            yield
        finally:
            self._active -= 1
            self._wake()

    async def _acquire(self) -> None:
        if self._active < self.limit and not self._waiters:
            self._active += 1
            return
        waiter = asyncio.get_running_loop().create_future()
        self._waiters.append(waiter)
        try:
            await waiter
        except asyncio.CancelledError:
            if waiter.cancelled():
                # Already gone when a holder ended between the cancellation and this line.
                with suppress(ValueError):
                    self._waiters.remove(waiter)
            else:  # granted at the moment of the cancellation: pass the place on
                self._active -= 1
                self._wake()
            raise

    def _wake(self) -> None:
        while self._waiters and self._active < self.limit:
            waiter = self._waiters.popleft()
            if not waiter.done():
                self._active += 1
                waiter.set_result(None)


async def run_bounded[T](factories: list[Callable[[], Awaitable[T]]], limit: int) -> list[T]:
    """Run the factories with at most ``limit`` at a time; results keep input order.

    ``limit`` 1 runs them one after another (the behaviour before R06-06). On the first
    failure the others are cancelled and that failure is raised.
    """
    if limit <= 1 or len(factories) <= 1:
        return [await factory() for factory in factories]
    semaphore = asyncio.Semaphore(limit)

    async def _one(factory: Callable[[], Awaitable[T]]) -> T:
        async with semaphore:
            return await factory()

    tasks = [asyncio.ensure_future(_one(factory)) for factory in factories]
    try:
        return list(await asyncio.gather(*tasks))
    except BaseException:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        raise
