"""A signal-delivered time limit reaches offloaded stage work cleanly (R15-01)."""

from __future__ import annotations

import asyncio
import signal
import threading
import time
from collections.abc import Iterator
from contextlib import aclosing
from typing import Any
from uuid import uuid4

import pytest
from ingestion_golden_support import (
    FakeEmbeddings,  # noqa: F401  (sets the strict-settings environment first)
)

from app.workers import async_runtime
from app.workers.async_runtime import get_worker_loop, run_async
from app.workers.ingestion.context import StageContext
from app.workers.ingestion.deps import current_deps
from app.workers.ingestion.offload import iterate_cpu, run_cpu
from app.workers.ingestion.options import IngestionOptions
from app.workers.ingestion.runner import run_inline
from app.workers.ingestion.stages.base import Stage, StageName, StageOutcome
from app.workers.ingestion.store import FAILED, MemoryStageStore


class _SoftLimit(Exception):
    """Stands in for celery's SoftTimeLimitExceeded."""


class _Recorder:
    async def emit_stage(self, **_: Any) -> None:
        return None


@pytest.fixture
def alarm() -> Iterator[None]:
    def _handler(signum: int, frame: Any) -> None:
        raise _SoftLimit

    previous = signal.signal(signal.SIGALRM, _handler)
    yield
    signal.setitimer(signal.ITIMER_REAL, 0)
    signal.signal(signal.SIGALRM, previous)


def _ctx(store: Any) -> StageContext:
    return StageContext(
        document_id=uuid4(),
        organization_id=str(uuid4()),
        user_id=str(uuid4()),
        request_id=None,
        run_id="run",
        claim_token="run",
        options=IngestionOptions(),
        deps=current_deps(),
        recorder=_Recorder(),  # type: ignore[arg-type]
        store=store,
    )


def _pending(loop: asyncio.AbstractEventLoop) -> list[asyncio.Task[Any]]:
    return [t for t in asyncio.all_tasks(loop) if not t.done()]


@pytest.mark.skipif(
    threading.current_thread() is not threading.main_thread(), reason="signals need main thread"
)
@pytest.mark.parametrize("mode", ["run_cpu", "iterate_cpu"])
def test_time_limit_marks_stage_failed_and_cleans_up(alarm: None, mode: str) -> None:
    store = MemoryStageStore()
    ctx = _ctx(store)
    events: list[str] = []

    def _slow() -> Iterator[int]:
        time.sleep(0.6)
        yield 1

    async def _run(_: StageContext) -> StageOutcome:
        try:
            if mode == "run_cpu":
                await run_cpu(time.sleep, 0.6)
            else:
                async for _item in iterate_cpu(_slow()):
                    pass
        except Exception:
            events.append("except")
            raise
        finally:
            events.append("finally")
            await run_cpu(events.append, "closed")
        return StageOutcome(metrics={})

    stage = Stage(name=StageName.extract, run=_run)
    signal.setitimer(signal.ITIMER_REAL, 0.1)
    with pytest.raises(_SoftLimit):
        run_async(run_inline(ctx, [stage]))

    assert "finally" in events and "closed" in events
    assert "except" not in events
    assert _pending(get_worker_loop()) == []
    loop = get_worker_loop()
    records = loop.run_until_complete(store.load())
    assert records["extract"].status == FAILED


def test_run_async_returns_value_and_reraises_without_pending_tasks() -> None:
    async def _ok() -> int:
        return 3

    assert run_async(_ok()) == 3

    async def _bad() -> None:
        asyncio.get_running_loop().create_task(asyncio.sleep(5))
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        run_async(_bad())
    assert _pending(async_runtime.get_worker_loop()) == []


@pytest.mark.skipif(
    threading.current_thread() is not threading.main_thread(), reason="signals need main thread"
)
def test_time_limit_during_pymupdf_page_waits_before_close(alarm: None) -> None:
    import fitz

    document = fitz.open()
    for index in range(3):
        document.new_page().insert_text((72, 72), f"page {index}")
    errors: list[BaseException] = []
    order: list[str] = []

    def _pages() -> Iterator[str]:
        for page in document:
            time.sleep(0.4)
            try:
                yield page.get_text()
            except Exception as exc:  # would be "document closed" on overlap
                errors.append(exc)
                raise
            order.append("page-done")

    async def _run(_: StageContext) -> StageOutcome:
        try:
            async with aclosing(iterate_cpu(_pages())) as pages:
                async for _page in pages:
                    pass
        finally:
            await run_cpu(document.close)
            order.append("closed")
        return StageOutcome(metrics={})

    store = MemoryStageStore()
    stage = Stage(name=StageName.extract, run=_run)
    signal.setitimer(signal.ITIMER_REAL, 0.1)
    with pytest.raises(_SoftLimit):
        run_async(run_inline(_ctx(store), [stage]))

    assert errors == []
    assert document.is_closed
    assert order[-1] == "closed"
