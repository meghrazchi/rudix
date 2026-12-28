"""CPU offload helpers keep the event loop responsive (R15-01)."""

from __future__ import annotations

import asyncio
import concurrent.futures
import threading
import time
from contextlib import aclosing

import pytest

from app.workers.ingestion.offload import _advance, iterate_cpu, run_cpu, run_cpu_coroutine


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


async def test_iterate_cpu_closes_iterator_on_early_exit() -> None:
    closed: list[str] = []

    def gen():
        try:
            yield 1
            yield 2
        finally:
            closed.append(threading.current_thread().name)

    async with aclosing(iterate_cpu(gen())) as items:
        async for _ in items:
            break
    assert closed
    assert closed[0] != threading.current_thread().name


async def test_iterate_cpu_cancel_waits_for_in_flight_step_before_close() -> None:
    events: list[str] = []
    started = threading.Event()

    def gen():
        try:
            started.set()
            time.sleep(0.2)
            events.append("step-done")
            yield 1
        finally:
            events.append("closed")

    async def consume() -> None:
        async for _ in iterate_cpu(gen()):
            pass

    task = asyncio.ensure_future(consume())
    while not started.is_set():
        await asyncio.sleep(0.01)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert events == ["step-done", "closed"]


async def test_iterate_cpu_asks_a_cancelled_step_to_end_early() -> None:
    started, stop = threading.Event(), threading.Event()

    def gen():
        started.set()
        assert stop.wait(30), "the step was not asked to stop"
        yield 1

    async def consume() -> None:
        async for _ in iterate_cpu(gen(), on_cancel=stop.set):
            pass

    task = asyncio.ensure_future(consume())
    while not started.is_set():
        await asyncio.sleep(0.01)
    begun = time.monotonic()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert time.monotonic() - begun < 10


def test_advance_skips_a_step_cancelled_before_it_started() -> None:
    step: concurrent.futures.Future[int] = concurrent.futures.Future()
    step.cancel()
    consumed = iter([1])
    _advance(consumed, step)
    assert next(consumed) == 1
