"""Offload CPU-bound ingestion work from the worker's event loop (R15-01).

OCR, page extraction, cleaning, DLP, and chunking are synchronous CPU work. Running them
on the event loop starves heartbeats and timeouts, so each call runs in a worker thread.
The thread pool is the default executor; one document is processed per task, so no
extra concurrency is introduced.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from typing import Any

_DONE: Any = object()


async def run_cpu[T](func: Callable[..., T], /, *args: Any, **kwargs: Any) -> T:
    """Run a blocking callable in a worker thread and return its result."""
    return await asyncio.to_thread(func, *args, **kwargs)


async def run_cpu_coroutine[T](awaitable: Awaitable[T]) -> T:
    """Run a coroutine that does CPU work only (no loop-bound I/O) on its own loop.

    Used for chunking strategies, which are ``async`` by protocol but never await I/O.
    """

    async def _wrap() -> T:
        return await awaitable

    return await asyncio.to_thread(asyncio.run, _wrap())


async def iterate_cpu[T](iterator: Iterator[T]) -> AsyncIterator[T]:
    """Async-iterate a blocking iterator, advancing it in a worker thread each step."""
    while True:
        item = await asyncio.to_thread(next, iterator, _DONE)
        if item is _DONE:
            return
        yield item
