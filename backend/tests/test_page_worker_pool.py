"""Page worker pool: order, lost children, retries, slots, and no leftover processes."""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest

import app.workers.celery_app  # noqa: F401 - connects the signal handlers
from app.workers.ingestion.page_workers import pool as pool_module
from app.workers.ingestion.page_workers import process as process_module
from app.workers.ingestion.page_workers.pool import PageLost, PagePool, PagesCancelled
from app.workers.ingestion.page_workers.process import (
    Child,
    ChildLost,
    PageWorkersUnavailable,
)
from app.workers.ingestion.page_workers.slots import HostSlots

FAKE_CHILD = Path(__file__).with_name("fake_page_child.py")


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    # An ended process stays a zombie (state Z) where process 1 does not reap orphans.
    state = subprocess.run(
        ["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True, check=False
    ).stdout.strip()
    return bool(state) and not state.startswith("Z")


def _wait_until(condition: Callable[[], bool], seconds: float = 10.0) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.02)
    return condition()


class Env:
    def __init__(self, tmp_path: Path) -> None:
        self.state = tmp_path / "state"
        self.state.mkdir()
        self.slots = HostSlots(tmp_path / "slots", 4)
        self.timed_out: list[int] = []

    def job(self, **values: Any) -> dict[str, Any]:
        return {"kind": "ocr", "state": str(self.state), **values}

    def pids(self) -> list[int]:
        return [int(p.name.removeprefix("pid-")) for p in self.state.glob("pid-*")]

    def pool(
        self,
        pages: int,
        *,
        batch: int = 1,
        workers: int = 3,
        limited: bool = True,
        cancelled: threading.Event | None = None,
        **job: Any,
    ) -> PagePool:
        def timed_out(page: int) -> dict[str, Any]:
            self.timed_out.append(page)
            return {"page": page, "timed_out": True}

        return PagePool(
            self.job(**job),
            range(1, pages + 1),
            batch=batch,
            workers=workers,
            slots=self.slots,
            timed_out_page=timed_out if limited else None,
            cancelled=cancelled,
            log_ids={"document_id": "doc-1", "organization_id": "org-1", "run_id": "run-1"},
        )


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Env:
    monkeypatch.setattr(process_module, "child_command", lambda: [sys.executable, str(FAKE_CHILD)])
    return Env(tmp_path)


def _numbers(results: list[dict[str, Any]]) -> list[int]:
    return [r["page"] for r in results]


def test_results_come_in_page_order_from_several_processes(env: Env) -> None:
    results = list(env.pool(12, batch=2, behaviour={"1": "slow"}))
    assert _numbers(results) == list(range(1, 13))
    assert len({r["pid"] for r in results}) > 1
    assert not any(_alive(pid) for pid in env.pids())


@pytest.mark.parametrize("batch", [1, 4])
def test_a_crashed_child_is_replaced_and_its_pages_run_again(env: Env, batch: int) -> None:
    results = list(env.pool(8, batch=batch, behaviour={"3": "crash_once"}))
    assert _numbers(results) == list(range(1, 9))


@pytest.fixture
def events(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, dict[str, Any]]]:
    """Log events and counted lost pages of the pool."""
    seen: list[tuple[str, dict[str, Any]]] = []
    for level in ("warning", "error"):
        monkeypatch.setattr(
            pool_module.logger, level, lambda event, **fields: seen.append((event, fields))
        )
    monkeypatch.setattr(
        pool_module, "record_page_lost", lambda *labels: seen.append(("metric", {"l": labels}))
    )
    return seen


@pytest.mark.parametrize(
    # Batch, then alone, then alone in a new process; a batch of one page skips the first.
    ("batch", "attempts"),
    [(1, 2), (4, 3)],
)
def test_a_page_that_keeps_ending_its_process_fails_the_job(
    env: Env, events: list[tuple[str, dict[str, Any]]], batch: int, attempts: int
) -> None:
    """Never an empty page: its text would be missing from an indexed document."""
    results = []
    with pytest.raises(PageLost) as lost:
        for result in env.pool(8, batch=batch, behaviour={"3": "crash"}, workers=1):
            results.append(result)
    assert (lost.value.page, lost.value.reason) == (3, "crashed")
    assert all("timed_out" not in result for result in results) and env.timed_out == []
    names = [name for name, _ in events]
    assert names == ["ingestion.page_worker_lost"] * attempts + ["metric", "ingestion.page_lost"]
    assert events[-2][1] == {"l": ("ocr", "crashed")}


def test_log_lines_of_a_lost_page_name_the_document(
    env: Env, events: list[tuple[str, dict[str, Any]]]
) -> None:
    with pytest.raises(PageLost):
        list(env.pool(1, behaviour={"1": "crash"}))
    logged = [fields for name, fields in events if name != "metric"]
    ids = {"document_id": "doc-1", "organization_id": "org-1", "run_id": "run-1"}
    assert len(logged) == 3 and all(ids.items() <= fields.items() for fields in logged)
    assert logged[-1] == {"kind": "ocr", "reason": "crashed", "page": 1, **ids}


@pytest.mark.parametrize("batch", [1, 2])
def test_a_page_over_a_configured_time_limit_is_a_failed_page(
    env: Env, events: list[tuple[str, dict[str, Any]]], batch: int
) -> None:
    results = list(env.pool(2, batch=batch, behaviour={"1": "alarm"}, workers=1))
    assert env.timed_out == [1] and results[0] == {"page": 1, "timed_out": True}
    assert _numbers(results) == [1, 2]
    assert ("metric", {"l": ("ocr", "timed_out")}) in events


def test_without_a_time_limit_a_timed_out_page_is_retried_and_then_lost(env: Env) -> None:
    pool = env.pool(2, limited=False, behaviour={"1": "alarm_once"}, workers=1)
    assert _numbers(list(pool)) == [1, 2]
    with pytest.raises(PageLost, match="timed_out"):
        list(env.pool(2, limited=False, behaviour={"1": "alarm"}, workers=1))


def test_a_page_that_ended_a_process_never_runs_in_the_task(env: Env) -> None:
    """The replacement cannot start: that must not look like "no page workers here", after
    which the caller would run the same page in its own process."""
    pool = env.pool(4, workers=1, start="only_first", behaviour={"1": "crash"})
    with pytest.raises(PageLost):
        list(pool)


def test_a_lost_page_wins_over_a_process_that_did_not_start(env: Env) -> None:
    pool = env.pool(2, workers=1, behaviour={"1": "crash"})
    pool._error = PageWorkersUnavailable("OSError")
    with pytest.raises(PageLost):
        list(pool)


def test_a_child_over_its_memory_limit_is_replaced(env: Env) -> None:
    results = list(env.pool(3, workers=1, one_batch_per_process=True))
    assert len({r["pid"] for r in results}) == 3


@pytest.mark.parametrize("start", ["exit", "error"])
def test_children_that_cannot_start_make_the_pool_unavailable(env: Env, start: str) -> None:
    with pytest.raises(PageWorkersUnavailable) as error:
        list(env.pool(4, start=start))
    # A file that cannot be opened is not a failing installation.
    assert error.value.reason == {"exit": "unavailable", "error": "open_failed"}[start]


def test_an_executable_that_does_not_exist_makes_the_pool_unavailable(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(process_module, "child_command", lambda: ["/nonexistent/python"])
    with pytest.raises(PageWorkersUnavailable, match="FileNotFoundError"):
        list(env.pool(4))


def test_a_failing_page_handler_reaches_the_consumer(env: Env) -> None:
    pool = env.pool(6, behaviour={"1": "alarm"})

    def broken(page: int) -> dict[str, Any]:
        raise RuntimeError("handler")

    pool._timed_out_page = broken
    with pytest.raises(RuntimeError, match="handler"):
        list(pool)


def test_closing_the_results_kills_a_child_that_hangs(env: Env) -> None:
    started = time.monotonic()
    with closing(iter(env.pool(6, workers=2, behaviour={"2": "hang"}))) as results:
        assert next(results)["page"] == 1
        assert _wait_until((env.state / "hanging").exists)
    assert time.monotonic() - started < 15
    assert not any(_alive(pid) for pid in env.pids())


@pytest.mark.parametrize("hang", [{"behaviour": {"1": "hang"}}, {"start": "hang"}])
def test_a_cancelled_stage_stops_children_that_give_no_result(
    env: Env, hang: dict[str, Any]
) -> None:
    """Also while a child still opens the file."""
    cancelled = threading.Event()
    pool = env.pool(4, workers=2, cancelled=cancelled, **hang)
    timer = threading.Timer(1.0, cancelled.set)
    timer.start()
    started = time.monotonic()
    with pytest.raises(PagesCancelled):
        list(pool)
    assert time.monotonic() - started < 15  # a hanging child sleeps for 60 s
    assert env.pids() and not any(_alive(pid) for pid in env.pids())


def test_a_cancelled_stage_takes_no_further_result(env: Env) -> None:
    cancelled = threading.Event()
    with closing(iter(env.pool(4, cancelled=cancelled))) as results:
        next(results)
        cancelled.set()
        with pytest.raises(PagesCancelled):
            next(results)


def test_a_slow_consumer_bounds_the_finished_batches(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(pool_module, "_WINDOW", 2)
    pool = env.pool(30, workers=2)
    with closing(iter(pool)) as results:
        next(results)
        time.sleep(0.5)
        assert pool._next <= 1 + 2 * 2
        assert _numbers(list(results)) == list(range(2, 31))


def test_without_free_slots_only_the_first_process_runs(env: Env, tmp_path: Path) -> None:
    held = [env.slots.acquire() for _ in range(4)]
    assert None not in held and env.slots.acquire() is None
    results = list(env.pool(6))
    assert _numbers(results) == list(range(1, 7))
    assert len({r["pid"] for r in results}) == 1
    for handle in held:
        HostSlots.release(handle)
    assert len({r["pid"] for r in env.pool(6, behaviour={"1": "slow"})}) > 1


def test_an_extra_process_ends_when_another_task_takes_its_slot(env: Env) -> None:
    class Taken(HostSlots):
        calls = 0

        def acquire(self) -> int | None:
            if threading.current_thread() is not first[0]:
                self.calls += 1
                return super().acquire() if self.calls == 1 else None
            # On a busy machine the first process could finish all pages before the other
            # one asks for its slot again.
            deadline = time.monotonic() + 30
            while self.calls < 2 and time.monotonic() < deadline:
                time.sleep(0.001)
            return super().acquire()

    first: list[Any] = [None]
    slots = Taken(env.slots._directory, 4)
    env.slots = slots
    pool = env.pool(8, workers=2, behaviour={"1": "slow", "3": "slow"})
    work = pool._work

    def tagged(extra: bool) -> None:
        if not extra:
            first[0] = threading.current_thread()
        else:
            while first[0] is None:
                time.sleep(0.001)
        work(extra)

    pool._work = tagged  # type: ignore[method-assign]
    results = list(pool)
    assert _numbers(results) == list(range(1, 9)) and slots.calls >= 2
    assert not any(_alive(pid) for pid in env.pids())


def test_a_stopped_pool_claims_nothing_and_kills_a_child_that_just_started(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    pool = env.pool(2)
    pool._stop()
    assert pool._claim() is None
    with pytest.raises(PageWorkersUnavailable, match="crashed"):
        pool._start()
    assert pool._children == set()
    monkeypatch.setattr(pool, "_start", lambda: _DeadChild())
    fresh, results = pool._run(None, [1])
    assert (fresh, results) == (None, [])


class _DeadChild:
    def pages(self, _: list[int]) -> list[dict[str, Any]]:
        raise ChildLost("crashed")

    def close(self) -> None:
        return None


def test_a_batch_claimed_by_nobody_ends_the_wait(env: Env) -> None:
    with pytest.raises(PageWorkersUnavailable, match="stopped"):
        env.pool(2)._wait_for(0)


def test_the_last_batch_can_be_claimed_by_another_process(env: Env) -> None:
    pool = env.pool(2, workers=1)
    waits = iter([True, True, True, True])
    pool._wait_for_work = lambda: next(waits, False)  # type: ignore[method-assign]
    assert _numbers(list(pool)) == [1, 2]


def test_close_kills_a_child_that_ignores_the_end_of_input(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(process_module, "_EXIT_SECONDS", 0.1)
    child = Child()
    child.open(env.job(behaviour={"1": "hang"}))
    assert child._process.stdin is not None
    child._process.stdin.write(b'{"pages": [1]}\n')
    child._process.stdin.flush()
    assert _wait_until((env.state / "hanging").exists)
    child._process.stdin.write(b"unread")  # flushed by close(), which may then fail
    child.close()
    assert child._process.returncode == -signal.SIGKILL


def test_an_exchange_with_a_dead_child_reports_why(env: Env) -> None:
    child = Child()
    child.open(env.job())
    os.kill(child._process.pid, signal.SIGKILL)
    child._process.wait()
    with pytest.raises(ChildLost) as lost:
        child.pages([1])
    assert lost.value.reason == "crashed"
    child.close()
    with pytest.raises(ChildLost):
        child.pages([1])


def test_child_environment_has_no_credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "placeholder")
    monkeypatch.setenv("DATABASE_URL", "placeholder")
    env = process_module.child_env()
    assert set(env) <= {*process_module._ENV_NAMES, "PYTHONPATH", "OMP_THREAD_LIMIT"}
    assert env["PYTHONPATH"] == str(Path(__file__).resolve().parents[1])
    module, parent = process_module.child_command()[-2:]
    assert module.endswith("page_workers.entry") and parent == str(os.getpid())


def test_no_child_survives_a_killed_worker(tmp_path: Path) -> None:
    """The parent gets SIGKILL while its children work. Linux ends them at once; elsewhere
    end of input ends them after the batch."""
    scan = Path(__file__).parent / "fixtures" / "docproc_corpus" / "files" / "large_text_200p.pdf"
    code = f"""
import sys, time
from pathlib import Path
from app.workers.ingestion.page_workers.process import Child
job = dict(kind="pdf", options={{}}, path={str(scan)!r}, page_timeout_seconds=30, max_rss_mb=4096)
children = [Child() for _ in range(2)]
for child in children:
    child.open(job)
print(*[c._process.pid for c in children], flush=True)
children[0]._process.stdin.write(b'{{"pages": [1, 2, 3, 4, 5, 6, 7, 8]}}\\n')
children[0]._process.stdin.flush()
time.sleep(60)
"""
    parent = subprocess.Popen(
        [sys.executable, "-c", code], stdout=subprocess.PIPE, cwd=Path(__file__).parents[1]
    )
    assert parent.stdout is not None
    pids = [int(value) for value in parent.stdout.readline().split()]
    assert len(pids) == 2 and all(_alive(pid) for pid in pids)
    parent.kill()
    parent.wait()
    parent.stdout.close()
    assert _wait_until(lambda: not any(_alive(pid) for pid in pids))


# --- Fairness -------------------------------------------------------------------------


def _run_in_thread(pool: PagePool, finished: list[float]) -> threading.Thread:
    def consume() -> None:
        list(pool)
        finished.append(time.monotonic())

    thread = threading.Thread(target=consume)
    thread.start()
    return thread


def test_a_running_task_leaves_a_slot_to_a_second_one(env: Env, tmp_path: Path) -> None:
    """Two slots, both used by the first task: after its quantum its extra process gives way
    to the second task, long before the first task ends."""
    env.slots = HostSlots(tmp_path / "two", 2)
    slow = {str(page): "slow" for page in range(1, 81)}  # 0.3 s each, so 12 s on two
    finished: list[float] = []
    first = _run_in_thread(env.pool(80, workers=2, behaviour=slow), finished)
    assert _wait_until(lambda: len(env.pids()) == 2)
    (tmp_path / "second").mkdir()
    second = Env(tmp_path / "second")
    second.slots = HostSlots(tmp_path / "two", 2)
    other = _run_in_thread(second.pool(20, workers=2, behaviour=slow), [])
    assert _wait_until(lambda: len(second.pids()) >= 1)
    started = time.monotonic()
    assert _wait_until(lambda: sum(map(_alive, env.pids())) == 1, seconds=8)
    assert finished == [] and time.monotonic() - started < 5 * pool_module.SLOT_QUANTUM_SECONDS
    other.join()
    first.join()


@pytest.mark.parametrize(
    ("quantum", "waiting", "gives_way"),
    [(0.01, True, True), (60.0, True, False), (0.01, False, False)],
)
def test_an_extra_process_gives_way_after_its_quantum_to_a_waiting_one(
    env: Env, monkeypatch: pytest.MonkeyPatch, quantum: float, waiting: bool, gives_way: bool
) -> None:
    """It stays away for longer than a waiting process takes to look for a slot."""
    monkeypatch.setattr(pool_module, "SLOT_QUANTUM_SECONDS", quantum)
    monkeypatch.setattr(env.slots, "contended", lambda: waiting)
    pool = env.pool(8, workers=2, behaviour={"1": "slow", "2": "slow"})
    pauses: list[tuple[float, int]] = []
    free = env.slots

    def pause(seconds: float) -> None:
        taken = [free.acquire() for _ in range(free._count)]
        pauses.append((seconds, sum(handle is not None for handle in taken)))
        for handle in taken:
            HostSlots.release(handle)

    pool._pause = pause  # type: ignore[method-assign]
    assert _numbers(list(pool)) == list(range(1, 9))
    assert bool(pauses) is gives_way
    # Its own slot is free meanwhile: at most the first process holds one.
    assert all(s > pool_module.SLOT_POLL_SECONDS and count >= 3 for s, count in pauses)


def test_a_task_alone_keeps_its_processes(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(pool_module, "SLOT_QUANTUM_SECONDS", 0.01)
    results = list(env.pool(8, workers=2, behaviour={str(p): "slow" for p in range(1, 9)}))
    assert _numbers(results) == list(range(1, 9)) and len(env.pids()) == 2
