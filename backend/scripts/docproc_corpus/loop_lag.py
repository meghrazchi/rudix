"""Event-loop lag while OCR runs inline versus in a worker thread (1.5.0, R15-01)."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from typing import Any

TICK_S = 0.01


async def _max_gap(work: Callable[[], Any], *, offload: bool) -> float:
    gaps: list[float] = []
    stop = asyncio.Event()

    async def heartbeat() -> None:
        last = time.perf_counter()
        while not stop.is_set():
            await asyncio.sleep(TICK_S)
            now = time.perf_counter()
            gaps.append(now - last)
            last = now

    task = asyncio.create_task(heartbeat())
    await asyncio.sleep(TICK_S * 3)
    if offload:
        await asyncio.to_thread(work)
    else:
        work()
    await asyncio.sleep(TICK_S * 3)
    stop.set()
    await task
    return max(gaps)


def measure_loop_lag(work: Callable[[], Any]) -> dict[str, float]:
    """Longest heartbeat gap (seconds) with the work run on the loop and off it."""
    return {
        "inline_max_gap_s": asyncio.run(_max_gap(work, offload=False)),
        "offloaded_max_gap_s": asyncio.run(_max_gap(work, offload=True)),
        "tick_s": TICK_S,
    }
