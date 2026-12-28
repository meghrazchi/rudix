"""The database of the simulations survives a worker that is stopped while it waits."""

from __future__ import annotations

import asyncio
import threading

import pytest
from sqlalchemy import text

from tests.connector_simulation import world as world_module
from tests.connector_simulation.world import World

pytestmark = pytest.mark.timeout(60)


async def test_a_cancelled_wait_never_shares_its_connection(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Closing at once, while the thread still waits for the writer, crashes the interpreter."""
    inside: dict[int, int] = {}
    shared: list[int] = []
    original = world_module._without_thread

    async def watched(self, fn, *args, **kwargs):  # type: ignore[no-untyped-def]
        def alone(*args, **kwargs):  # type: ignore[no-untyped-def]
            me, holder = threading.get_ident(), inside.get(id(self))
            if holder is not None and holder != me:
                shared.append(holder)
            inside[id(self)] = me
            try:
                return fn(*args, **kwargs)
            finally:
                inside.pop(id(self), None)

        return await original(self, alone, *args, **kwargs)

    monkeypatch.setattr("aiosqlite.Connection._execute", watched)

    async def wait_for_the_writer() -> None:
        async with world.sessions() as session, session.begin():
            await session.execute(text("SELECT 1"))

    loop = asyncio.get_running_loop()
    async with world.sessions() as session, session.begin():
        await session.execute(text("SELECT 1"))
        waiting = asyncio.create_task(wait_for_the_writer())
        for _ in range(2000):
            # Real time: the thread has to reach SQLite.
            await loop.run_in_executor(None, threading.Event().wait, 0.001)
            if inside:
                break
        assert inside, "the second connection does not wait"
        waiting.cancel()
        closing = asyncio.gather(waiting, return_exceptions=True)
        for _ in range(20):
            await loop.run_in_executor(None, threading.Event().wait, 0.001)
    assert isinstance((await closing)[0], asyncio.CancelledError)
    assert shared == []
    await wait_for_the_writer()
