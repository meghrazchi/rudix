"""Run coroutines of the export's event loop from the thread that writes the archive.

The archive writer is synchronous (tar, gzip, scrypt and AES-GCM are blocking work), so it
runs in a worker thread. It pulls database batches and object chunks by handing coroutines
back to the loop that owns the sessions and clients.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import threading
from collections.abc import AsyncIterator, Coroutine, Iterator
from typing import Any, Final

DEFAULT_CALL_TIMEOUT_SECONDS: Final[float] = 600.0


class BridgeClosed(RuntimeError):
    """The loop is closed, was stopped, or the export was cancelled; the writer must stop."""


class LoopBridge:
    """Hands coroutines to the owning loop. It never blocks the writer thread forever.

    A call fails with ``BridgeClosed`` when the bridge was closed (the export was cancelled),
    the loop is closed, or the loop does not answer within ``timeout`` seconds.
    """

    def __init__(
        self, loop: asyncio.AbstractEventLoop, *, timeout: float = DEFAULT_CALL_TIMEOUT_SECONDS
    ) -> None:
        self._loop = loop
        self._timeout = timeout
        self._closed = threading.Event()

    def close(self) -> None:
        """Make every later (and in-flight) ``run`` fail fast; safe to call from any thread."""
        self._closed.set()

    def run[T](self, coro: Coroutine[Any, Any, T]) -> T:
        if self._closed.is_set() or self._loop.is_closed():
            coro.close()
            raise BridgeClosed("the export loop is no longer available")
        try:
            future = asyncio.run_coroutine_threadsafe(coro, self._loop)
        except RuntimeError as exc:
            coro.close()
            raise BridgeClosed("the export loop is no longer available") from exc
        waited = 0.0
        while True:
            try:
                return future.result(timeout=min(1.0, self._timeout))
            except concurrent.futures.TimeoutError:
                waited += min(1.0, self._timeout)
                if self._closed.is_set() or self._loop.is_closed() or waited >= self._timeout:
                    future.cancel()
                    raise BridgeClosed("the export loop did not answer") from None
            except concurrent.futures.CancelledError as exc:
                raise BridgeClosed("the export loop cancelled the call") from exc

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
