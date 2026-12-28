"""A time limit for one call to a provider that holds even when the call ignores it."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable
from typing import Any

from app.domains.connectors.services.provider_adapter import ConnectorProviderUnavailableError

_CLEANUP_SECONDS = 5.0


class CallTimeoutError(ConnectorProviderUnavailableError):
    """The source did not answer within the time limit."""


async def with_deadline[T](call: Awaitable[T], seconds: float) -> T:
    """The result of ``call``, or ``CallTimeoutError`` after ``seconds``.

    ``asyncio.timeout`` waits until the cancelled call has ended; this does not, so a call
    that swallows its cancellation cannot hold the run either.
    """
    task: asyncio.Future[T] = asyncio.ensure_future(call)
    try:
        await asyncio.wait({task}, timeout=seconds)
    except asyncio.CancelledError:
        await _abandon(task)
        raise
    if not task.done():
        await _abandon(task)
        raise CallTimeoutError(f"The source did not answer within {seconds:g} seconds.")
    if task.cancelled():
        raise ConnectorProviderUnavailableError("The call to the source was interrupted.")
    return task.result()


async def _abandon(task: asyncio.Future[Any]) -> None:
    task.cancel()
    # Read the outcome whenever it comes, so asyncio does not report it as lost.
    task.add_done_callback(lambda done: done.cancelled() or done.exception())
    await asyncio.wait({task}, timeout=_CLEANUP_SECONDS)
