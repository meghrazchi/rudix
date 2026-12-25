"""Parent side: hands page batches to child processes and yields results in order.

One thread per child does the blocking pipe I/O. Batches are claimed in order and at most
``_WINDOW`` per child are finished ahead of the consumer, so a slow consumer (artifact
writes) bounds the memory held here. Closing the generator (the end of the job, a failure, a
cancelled stage) kills the children and joins the threads.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from typing import Any

from app.core.logging import get_logger
from app.core.metrics_ingest import record_page_lost, record_page_worker_lost
from app.workers.ingestion.page_workers.process import (
    TIMED_OUT,
    Child,
    ChildLost,
    PageWorkersUnavailable,
)
from app.workers.ingestion.page_workers.slots import SLOT_POLL_SECONDS, HostSlots

logger = get_logger("worker.ingestion")

_WINDOW = 4
# An extra process keeps its slot this long before it gives way to a waiting one, so that a
# process is not started again after every batch.
SLOT_QUANTUM_SECONDS = 1.0
_CANCEL_POLL_SECONDS = 0.1


class PageLost(Exception):
    """A page ended its process twice. Its text is unknown, so the stage must not go on."""

    def __init__(self, page: int, reason: str) -> None:
        super().__init__(f"page {page}: {reason}")
        self.page = page
        self.reason = reason


class PagesCancelled(Exception):
    """The stage was cancelled; the children are killed when the generator is closed."""


class PagePool:
    """Results of ``pages`` in order, produced by up to ``workers`` child processes.

    ``timed_out_page`` builds the result of a page over the page time limit; without it (no
    limit configured) such a page is lost like one that crashes.
    """

    def __init__(
        self,
        job: dict[str, Any],
        pages: Sequence[int],
        *,
        batch: int,
        workers: int,
        slots: HostSlots,
        timed_out_page: Callable[[int], dict[str, Any]] | None = None,
        cancelled: threading.Event | None = None,
        log_ids: Mapping[str, str] | None = None,
    ) -> None:
        self._job = job
        self._batches = [list(pages[i : i + batch]) for i in range(0, len(pages), batch)]
        self._workers = min(workers, len(self._batches))
        self._slots = slots
        self._timed_out_page = timed_out_page
        self._cancelled = cancelled or threading.Event()
        self._log_ids = dict(log_ids or {})
        self._changed = threading.Condition()
        self._results: dict[int, list[dict[str, Any]]] = {}
        self._next = 0
        self._consumed = 0
        self._running = 0
        self._stopped = False
        self._error: BaseException | None = None
        self._children: set[Child] = set()
        self._yielded_at = float("-inf")

    def __iter__(self) -> Iterator[dict[str, Any]]:
        threads = [
            threading.Thread(target=self._work, args=(index > 0,), daemon=True)
            for index in range(self._workers)
        ]
        self._running = len(threads)
        for thread in threads:
            thread.start()
        try:
            for index in range(len(self._batches)):
                yield from self._wait_for(index)
        finally:
            self._stop()
            for thread in threads:
                thread.join()

    def _wait_for(self, index: int) -> list[dict[str, Any]]:
        def settled() -> bool:
            return index in self._results or self._running == 0 or self._stopped

        with self._changed:
            while True:
                if self._cancelled.is_set():
                    raise PagesCancelled
                if self._changed.wait_for(settled, timeout=_CANCEL_POLL_SECONDS):
                    break
            if index not in self._results:
                raise self._error or PageWorkersUnavailable("stopped")
            self._consumed = index + 1
            self._changed.notify_all()
            return self._results.pop(index)

    def _stop(self) -> None:
        with self._changed:
            self._stopped = True
            self._changed.notify_all()
            children = list(self._children)
        for child in children:
            child.kill()

    def _work(self, extra: bool) -> None:
        child: Child | None = None
        index: int | None = None
        slot = _ThreadSlot(self._slots, required=extra)
        try:
            while self._wait_for_work():
                if not slot.take():
                    # Another task took the CPU: free this child's memory and wait.
                    self._discard(child)
                    child = None
                    self._pause(SLOT_POLL_SECONDS)
                    continue
                child = child or self._start()
                index = self._claim()
                if index is not None:
                    child, pages = self._run(child, self._batches[index])
                    self._store(index, pages)
                    index = None
                slot.give_back()
                if slot.held_for() >= SLOT_QUANTUM_SECONDS and self._may_yield():
                    slot.reset()
                    self._pause(2 * SLOT_POLL_SECONDS)  # long enough for a waiter to take it
        except BaseException as exc:
            with self._changed:
                # Without a process the caller may run the pages itself; not after a page that
                # ended two processes, so a lost page wins.
                if self._error is None or isinstance(exc, PageLost):
                    self._error = exc
                # A child that cannot start does not matter while another one works, but a
                # claimed batch without a result would block the consumer: end the pool.
                self._stopped = self._stopped or index is not None
                self._changed.notify_all()
        finally:
            slot.close()
            self._discard(child)
            with self._changed:
                self._running -= 1
                self._changed.notify_all()

    def _store(self, index: int, pages: list[dict[str, Any]]) -> None:
        with self._changed:
            self._results[index] = pages
            self._changed.notify_all()

    def _pause(self, seconds: float) -> None:
        with self._changed:
            self._changed.wait_for(lambda: self._stopped, timeout=seconds)

    def _may_yield(self) -> bool:
        """True when another process waits for a slot. This task gives up at most one slot
        per quantum, so two tasks settle near an equal share instead of swapping all."""
        with self._changed:
            now = time.monotonic()
            if now - self._yielded_at < SLOT_QUANTUM_SECONDS or not self._slots.contended():
                return False
            self._yielded_at = now
            return True

    def _wait_for_work(self) -> bool:
        """False when every batch is claimed or the pool stopped; waits for the window."""
        with self._changed:
            self._changed.wait_for(lambda: self._finished() or self._in_window())
            return not self._finished()

    def _finished(self) -> bool:
        return self._stopped or self._next >= len(self._batches)

    def _in_window(self) -> bool:
        return self._next < self._consumed + _WINDOW * self._workers

    def _claim(self) -> int | None:
        with self._changed:
            if self._finished() or not self._in_window():
                return None  # another thread took the batch since ``_wait_for_work``
            self._next += 1
            return self._next - 1

    def _start(self) -> Child:
        child = Child()
        # Known to ``_stop`` before the file is opened, which can take long.
        with self._changed:
            self._children.add(child)
            stopped = self._stopped
        try:
            if stopped:
                child.kill()
            child.open(self._job)
        except BaseException:
            self._discard(child)
            raise
        return child

    def _discard(self, child: Child | None) -> None:
        if child is not None:
            with self._changed:
                self._children.discard(child)
            child.close()

    def _run(
        self, child: Child | None, pages: list[int], *, retry: bool = True
    ) -> tuple[Child | None, list[dict[str, Any]]]:
        """Results of one batch. The pages of a lost child run again one by one; the page
        that ends its process runs once more alone in a new one, and then the job fails."""
        child = child or self._start()
        try:
            results = child.pages(pages)
        except ChildLost as lost:
            self._discard(child)
            if self._stopped:
                return None, []
            self._note_lost_process(lost.reason, pages)
            if len(pages) == 1:
                if lost.reason == TIMED_OUT and self._timed_out_page is not None:
                    self._note_lost_page(pages[0], lost.reason)
                    return None, [self._timed_out_page(pages[0])]
                if not retry:
                    self._note_lost_page(pages[0], lost.reason)
                    raise PageLost(pages[0], lost.reason) from lost
            child, results = None, []
            for page in pages:
                try:
                    child, single = self._run(child, [page], retry=len(pages) > 1)
                except PageWorkersUnavailable as exc:
                    # The caller's own process must not try a page that ended this one.
                    self._note_lost_page(page, lost.reason)
                    raise PageLost(page, lost.reason) from exc
                results += single
            return child, results
        if child.finished:
            self._discard(child)
            child = None
        return child, results

    def _note_lost_process(self, reason: str, pages: list[int]) -> None:
        kind = str(self._job["kind"])
        record_page_worker_lost(kind, reason)
        logger.warning(
            "ingestion.page_worker_lost",
            kind=kind,
            reason=reason,
            pages=len(pages),
            first_page=pages[0],
            **self._log_ids,
        )

    def _note_lost_page(self, page: int, reason: str) -> None:
        kind = str(self._job["kind"])
        record_page_lost(kind, reason)
        logger.error("ingestion.page_lost", kind=kind, reason=reason, page=page, **self._log_ids)


class _ThreadSlot:
    """The host slot of one pool thread; the task's first process (not ``required``) runs
    with or without one."""

    def __init__(self, slots: HostSlots, *, required: bool) -> None:
        self._slots, self._required = slots, required
        self._handle: int | None = None
        self._waiting: int | None = None
        self._since: float | None = None

    def take(self) -> bool:
        self._handle = self._slots.acquire()
        if self._handle is None and self._required:
            self._since = None
            if self._waiting is None:
                self._waiting = self._slots.announce()
            return False
        self._stop_waiting()
        if self._required:
            self._since = self._since or time.monotonic()
        return True

    def held_for(self) -> float:
        """Seconds this process has had a slot, over all batches (0 for the first process)."""
        return 0.0 if self._since is None else time.monotonic() - self._since

    def reset(self) -> None:
        self._since = None

    def give_back(self) -> None:
        self._slots.release(self._handle)
        self._handle = None

    def _stop_waiting(self) -> None:
        self._slots.release(self._waiting)
        self._waiting = None

    def close(self) -> None:
        self.give_back()
        self._stop_waiting()
