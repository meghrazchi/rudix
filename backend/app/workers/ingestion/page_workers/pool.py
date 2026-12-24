"""Parent side: hands page batches to child processes and yields results in order.

One thread per child does the blocking pipe I/O. Batches are claimed in order and at most
``_WINDOW`` per child are finished ahead of the consumer, so a slow consumer (artifact
writes) bounds the memory held here. Closing the generator (the end of the job, a failure, a
cancelled stage) kills the children and joins the threads.
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import threading
from collections.abc import Callable, Iterator, Sequence
from contextlib import AbstractContextManager, nullcontext, suppress
from pathlib import Path
from typing import Any

import app as app_package
from app.core.logging import get_logger
from app.core.metrics_ingest import record_page_worker_lost
from app.workers.ingestion.page_workers.slots import HostSlots

logger = get_logger("worker.ingestion")

_MODULE = "app.workers.ingestion.page_workers.entry"
_WINDOW = 4
_SLOT_POLL_SECONDS = 0.05
_EXIT_SECONDS = 5.0
# One reply line; a longer one is treated as a broken child.
MAX_REPLY_BYTES = 256 * 1024 * 1024
# The only variables a child gets: no credentials, because it parses untrusted files.
_ENV_NAMES = ("PATH", "HOME", "LANG", "LC_ALL", "TMPDIR", "TESSDATA_PREFIX", "LD_LIBRARY_PATH")

CRASHED = "crashed"
TIMED_OUT = "timed_out"


class PageWorkersUnavailable(Exception):
    """No child could be started; the caller runs the remaining pages in its own process."""


class ChildLost(Exception):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def child_command() -> list[str]:
    return [sys.executable, "-P", "-m", _MODULE]


def child_env() -> dict[str, str]:
    env = {name: os.environ[name] for name in _ENV_NAMES if name in os.environ}
    root = str(Path(str(app_package.__file__)).resolve().parents[1])
    env["PYTHONPATH"] = root
    env["OMP_THREAD_LIMIT"] = "1"  # parallelism is per page; the budget counts processes
    return env


class Child:
    """One page worker process and its pipe."""

    def __init__(self, job: dict[str, Any]) -> None:
        try:
            self._process = subprocess.Popen(
                child_command(),
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                env=child_env(),
            )
        except OSError as exc:
            raise PageWorkersUnavailable(type(exc).__name__) from exc
        try:
            ready = self._exchange(job)
        except ChildLost as exc:
            self.close()
            raise PageWorkersUnavailable(exc.reason) from exc
        if "error" in ready:
            self.close()
            raise PageWorkersUnavailable(str(ready["error"]))
        self.finished = False

    def pages(self, numbers: list[int]) -> list[dict[str, Any]]:
        reply = self._exchange({"pages": numbers})
        self.finished = bool(reply["last"])
        return list(reply["pages"])

    def _exchange(self, request: dict[str, Any]) -> dict[str, Any]:
        assert self._process.stdin is not None and self._process.stdout is not None
        try:
            self._process.stdin.write(json.dumps(request).encode("ascii") + b"\n")
            self._process.stdin.flush()
            line = self._process.stdout.readline(MAX_REPLY_BYTES)
            if line.endswith(b"\n"):
                return dict(json.loads(line))
        except (OSError, ValueError) as exc:  # a closed pipe, or a reply that is no JSON
            raise ChildLost(self._reason()) from exc
        raise ChildLost(self._reason())

    def _reason(self) -> str:
        self.kill()
        code = self._process.wait()
        return TIMED_OUT if code == -signal.SIGALRM else CRASHED

    def kill(self) -> None:
        # A child that already exited keeps its exit status; kill() is then a no-op.
        try:
            self._process.wait(timeout=0.05)
        except subprocess.TimeoutExpired:
            self._process.kill()

    def close(self) -> None:
        """End the child and reap it: end of input first, then a kill."""
        assert self._process.stdin is not None and self._process.stdout is not None
        for pipe in (self._process.stdin, self._process.stdout):
            with suppress(OSError):
                pipe.close()
        try:
            self._process.wait(timeout=_EXIT_SECONDS)
        except subprocess.TimeoutExpired:
            self._process.kill()
            self._process.wait()


class PagePool:
    """Results of ``pages`` in order, produced by up to ``workers`` child processes."""

    def __init__(
        self,
        job: dict[str, Any],
        pages: Sequence[int],
        *,
        batch: int,
        workers: int,
        slots: HostSlots,
        lost_page: Callable[[int, str], dict[str, Any]],
    ) -> None:
        self._job = job
        self._batches = [list(pages[i : i + batch]) for i in range(0, len(pages), batch)]
        self._workers = min(workers, len(self._batches))
        self._slots = slots
        self._lost_page = lost_page
        self._changed = threading.Condition()
        self._results: dict[int, list[dict[str, Any]]] = {}
        self._next = 0
        self._consumed = 0
        self._running = 0
        self._stopped = False
        self._error: BaseException | None = None
        self._children: set[Child] = set()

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
        with self._changed:
            self._changed.wait_for(lambda: index in self._results or self._running == 0)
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
        try:
            while self._wait_for_work():
                with self._slot(extra) as granted:
                    if not granted:
                        # Another task took the CPU: free this child's memory and wait.
                        self._discard(child)
                        child = None
                        continue
                    child = child or self._start()
                    index = self._claim()
                    if index is None:
                        continue
                    child, pages = self._run(child, self._batches[index])
                with self._changed:
                    self._results[index] = pages
                    index = None
                    self._changed.notify_all()
        except BaseException as exc:
            with self._changed:
                self._error = self._error or exc
                # A child that cannot start does not matter while another one works, but a
                # claimed batch without a result would block the consumer: end the pool.
                self._stopped = self._stopped or index is not None
                self._changed.notify_all()
        finally:
            self._discard(child)
            with self._changed:
                self._running -= 1
                self._changed.notify_all()

    def _slot(self, extra: bool) -> AbstractContextManager[bool]:
        if not extra:
            return _granted(self._slots)
        handle = self._slots.acquire()
        if handle is None:
            with self._changed:
                self._changed.wait_for(lambda: self._stopped, timeout=_SLOT_POLL_SECONDS)
            return nullcontext(False)
        return _held(self._slots, handle)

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
        child = Child(self._job)
        with self._changed:
            self._children.add(child)
            stopped = self._stopped
        if stopped:
            child.kill()
        return child

    def _discard(self, child: Child | None) -> None:
        if child is not None:
            with self._changed:
                self._children.discard(child)
            child.close()

    def _run(
        self, child: Child | None, pages: list[int], *, retry: bool = True
    ) -> tuple[Child | None, list[dict[str, Any]]]:
        """Results of one batch. A lost child's batch runs again page by page in new
        children; a page that loses its child twice, or times out, becomes a failed page."""
        child = child or self._start()
        try:
            results = child.pages(pages)
        except ChildLost as lost:
            self._discard(child)
            if self._stopped:
                return None, []
            record_page_worker_lost(str(self._job["kind"]), lost.reason)
            logger.warning(
                "ingestion.page_worker_lost",
                kind=self._job["kind"],
                reason=lost.reason,
                pages=len(pages),
                first_page=pages[0],
            )
            if len(pages) == 1 and (lost.reason == TIMED_OUT or not retry):
                return None, [self._lost_page(pages[0], lost.reason)]
            child, results = None, []
            for page in pages:
                child, single = self._run(child, [page], retry=len(pages) > 1)
                results += single
            return child, results
        if child.finished:
            self._discard(child)
            child = None
        return child, results


class _held(AbstractContextManager[bool]):
    def __init__(self, slots: HostSlots, handle: int | None) -> None:
        self._slots, self._handle = slots, handle

    def __enter__(self) -> bool:
        return True

    def __exit__(self, *_: object) -> None:
        self._slots.release(self._handle)


def _granted(slots: HostSlots) -> _held:
    """The first process of a task runs with or without a slot."""
    return _held(slots, slots.acquire())
