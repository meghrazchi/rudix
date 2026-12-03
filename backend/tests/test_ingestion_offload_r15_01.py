"""CPU offload helpers keep the event loop responsive (R15-01)."""

from __future__ import annotations

import asyncio
import threading
import time

import pytest

from app.workers.ingestion.offload import iterate_cpu, run_cpu, run_cpu_coroutine


async def test_run_cpu_runs_off_the_loop_thread() -> None:
    main = threading.get_ident()
    assert await run_cpu(lambda a, b=1: (threading.get_ident(), a + b), 1, b=2) != (main, 3)
    assert (await run_cpu(lambda a, b=1: a + b, 1, b=2)) == 3


async def test_run_cpu_propagates_errors() -> None:
    def boom() -> None:
        raise ValueError("bad")

    with pytest.raises(ValueError, match="bad"):
        await run_cpu(boom)


async def test_blocking_work_does_not_stall_heartbeats() -> None:
    ticks = 0

    async def heartbeat() -> None:
        nonlocal ticks
        while True:
            await asyncio.sleep(0.01)
            ticks += 1

    task = asyncio.create_task(heartbeat())
    await run_cpu(time.sleep, 0.2)
    task.cancel()
    assert ticks >= 5


async def test_run_cpu_coroutine_returns_result_and_errors() -> None:
    main = threading.get_ident()

    async def work() -> int:
        return threading.get_ident()

    assert await run_cpu_coroutine(work()) != main

    async def fail() -> int:
        raise RuntimeError("x")

    with pytest.raises(RuntimeError):
        await run_cpu_coroutine(fail())


async def test_iterate_cpu_yields_all_items_and_propagates_errors() -> None:
    assert [i async for i in iterate_cpu(iter([1, 2, 3]))] == [1, 2, 3]

    def gen():
        yield 1
        raise ValueError("mid")

    seen: list[int] = []
    with pytest.raises(ValueError, match="mid"):
        async for item in iterate_cpu(gen()):
            seen.append(item)
    assert seen == [1]
