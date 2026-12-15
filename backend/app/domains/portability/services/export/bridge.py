"""Run coroutines of the export's event loop from the thread that writes the archive.

The archive writer is synchronous (tar, gzip, scrypt and AES-GCM are blocking work), so it
runs in a worker thread. It pulls database batches and object chunks by handing coroutines
back to the loop that owns the sessions and clients.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Coroutine, Iterator
from typing import Any


class LoopBridge:
    def __init__(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    def run[T](self, coro: Coroutine[Any, Any, T]) -> T:
        return asyncio.run_coroutine_threadsafe(coro, self._loop).result()

    def iterate[T](self, source: AsyncIterator[T]) -> Iterator[T]:
        """Drive an async iterator from the worker thread, one item per call."""

        async def advance() -> tuple[bool, Any]:
            try:
                return True, await source.__anext__()
            except StopAsyncIteration:
                return False, None

        try:
            while True:
                more, item = self.run(advance())
                if not more:
                    return
                yield item
        finally:
            aclose = getattr(source, "aclose", None)
            if aclose is not None:
                self.run(aclose())
