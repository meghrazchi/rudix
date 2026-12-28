"""Offload CPU-bound ingestion work from the worker's event loop (R15-01).

OCR, page extraction, cleaning, DLP, and chunking are synchronous CPU work. Running them
on the event loop starves heartbeats and timeouts, so each call runs in a worker thread.
The thread pool is the default executor; one document is processed per task, so no
extra concurrency is introduced.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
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


def _advance(iterator: Iterator[Any], step: concurrent.futures.Future[Any]) -> None:
    if not step.set_running_or_notify_cancel():
        return
    try:
        step.set_result(next(iterator, _DONE))
    except BaseException as exc:
        step.set_exception(exc)


async def iterate_cpu[T](
    iterator: Iterator[T], *, on_cancel: Callable[[], None] | None = None
) -> AsyncIterator[T]:
    """Async-iterate a blocking iterator, advancing it in a worker thread each step.

    On cancellation the in-flight ``next`` call is awaited to completion before cleanup
    (a thread cannot be interrupted), and the iterator is then closed in a worker thread.
    ``on_cancel`` runs before that wait and may ask the step to end early.
    So generator ``finally`` blocks never overlap an in-flight step and run in order.
    """
    loop = asyncio.get_running_loop()
    try:
        while True:
            step: concurrent.futures.Future[Any] = concurrent.futures.Future()
            loop.run_in_executor(None, _advance, iterator, step)
            try:
                item = await asyncio.wrap_future(step)
            except asyncio.CancelledError:
                # Cancelling the wrapper cannot stop a running thread; wait for it.
                if on_cancel is not None:
                    on_cancel()
                await asyncio.to_thread(concurrent.futures.wait, [step])
                raise
            if item is _DONE:
                return
            yield item
    finally:
        close = getattr(iterator, "close", None)
        if close is not None:
            await asyncio.to_thread(close)
