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

from app.core.config import settings
from app.workers.ingestion.page_workers import pool as pool_module
from app.workers.ingestion.page_workers import slots as slots_module
from app.workers.ingestion.page_workers.pool import (
    Child,
    ChildLost,
    PagePool,
    PageWorkersUnavailable,
)
from app.workers.ingestion.page_workers.slots import HostSlots

FAKE_CHILD = Path(__file__).with_name("fake_page_child.py")


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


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
        self.lost: list[tuple[int, str]] = []

    def job(self, **values: Any) -> dict[str, Any]:
        return {"kind": "ocr", "state": str(self.state), **values}

    def pids(self) -> list[int]:
        return [int(p.name.removeprefix("pid-")) for p in self.state.glob("pid-*")]

    def pool(self, pages: int, *, batch: int = 1, workers: int = 3, **job: Any) -> PagePool:
        def lost(page: int, reason: str) -> dict[str, Any]:
            self.lost.append((page, reason))
            return {"page": page, "lost": reason}

        return PagePool(
            self.job(**job),
            range(1, pages + 1),
            batch=batch,
            workers=workers,
            slots=self.slots,
            lost_page=lost,
        )


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Env:
    monkeypatch.setattr(pool_module, "child_command", lambda: [sys.executable, str(FAKE_CHILD)])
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
    assert _numbers(results) == list(range(1, 9)) and env.lost == []


def test_a_page_that_kills_its_process_twice_fails_alone(env: Env) -> None:
    results = list(env.pool(8, batch=4, behaviour={"3": "crash"}))
    assert _numbers(results) == list(range(1, 9))
    assert env.lost == [(3, "crashed")] and results[2] == {"page": 3, "lost": "crashed"}


def test_a_crashing_single_page_batch_is_tried_twice(env: Env) -> None:
    list(env.pool(2, behaviour={"1": "crash"}, workers=1))
    assert env.lost == [(1, "crashed")]
    # The first process, its replacement, and the one for page 2.
    assert len(env.pids()) == 3


def test_a_page_over_its_time_limit_is_not_retried(env: Env) -> None:
    list(env.pool(2, behaviour={"1": "alarm"}, workers=1))
    assert env.lost == [(1, "timed_out")] and len(env.pids()) == 2


def test_a_child_over_its_memory_limit_is_replaced(env: Env) -> None:
    results = list(env.pool(3, workers=1, one_batch_per_process=True))
    assert len({r["pid"] for r in results}) == 3 and env.lost == []


@pytest.mark.parametrize("start", ["exit", "error"])
def test_children_that_cannot_start_make_the_pool_unavailable(env: Env, start: str) -> None:
    with pytest.raises(PageWorkersUnavailable):
        list(env.pool(4, start=start))


def test_an_executable_that_does_not_exist_makes_the_pool_unavailable(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(pool_module, "child_command", lambda: ["/nonexistent/python"])
    with pytest.raises(PageWorkersUnavailable, match="FileNotFoundError"):
        list(env.pool(4))


def test_a_failing_lost_page_handler_reaches_the_consumer(env: Env) -> None:
    pool = env.pool(6, behaviour={"1": "alarm"})

    def broken(page: int, reason: str) -> dict[str, Any]:
        raise RuntimeError("handler")

    pool._lost_page = broken
    with pytest.raises(RuntimeError, match="handler"):
        list(pool)


def test_closing_the_results_kills_a_child_that_hangs(env: Env) -> None:
    started = time.monotonic()
    with closing(iter(env.pool(6, workers=2, behaviour={"2": "hang"}))) as results:
        assert next(results)["page"] == 1
        assert _wait_until((env.state / "hanging").exists)
    assert time.monotonic() - started < 15
    assert not any(_alive(pid) for pid in env.pids()) and env.lost == []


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


def test_a_stopped_pool_claims_nothing_and_kills_a_child_that_just_started(env: Env) -> None:
    pool = env.pool(2)
    pool._stop()
    assert pool._claim() is None
    child = pool._start()
    assert child._process.wait(timeout=5) == -signal.SIGKILL
    pool._discard(child)
    pool._next = 0
    fresh, results = pool._run(None, [1])
    assert (fresh, results) == (None, []) and env.lost == []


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
    monkeypatch.setattr(pool_module, "_EXIT_SECONDS", 0.1)
    child = Child(env.job(behaviour={"1": "hang"}))
    assert child._process.stdin is not None
    child._process.stdin.write(b'{"pages": [1]}\n')
    child._process.stdin.flush()
    assert _wait_until((env.state / "hanging").exists)
    child._process.stdin.write(b"unread")  # flushed by close(), which may then fail
    child.close()
    assert child._process.returncode == -signal.SIGKILL


def test_an_exchange_with_a_dead_child_reports_why(env: Env) -> None:
    child = Child(env.job())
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
    env = pool_module.child_env()
    assert set(env) <= {*pool_module._ENV_NAMES, "PYTHONPATH", "OMP_THREAD_LIMIT"}
    assert env["PYTHONPATH"] == str(Path(__file__).resolve().parents[1])
    assert pool_module.child_command()[-1].endswith("page_workers.entry")


def test_no_child_survives_a_killed_worker(tmp_path: Path) -> None:
    """The parent gets SIGKILL while its children work; end of input ends them."""
    scan = Path(__file__).parent / "fixtures" / "docproc_corpus" / "files" / "large_text_200p.pdf"
    code = f"""
import sys, time
from pathlib import Path
from app.workers.ingestion.page_workers.pool import Child
job = dict(kind="pdf", options={{}}, path={str(scan)!r}, page_timeout_seconds=30, max_rss_mb=4096)
children = [Child(job) for _ in range(2)]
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


# --- Slots and budget -----------------------------------------------------------------


def test_slots_are_shared_between_instances_and_freed(tmp_path: Path) -> None:
    one, two = HostSlots(tmp_path / "s", 2), HostSlots(tmp_path / "s", 2)
    first, second = one.acquire(), two.acquire()
    assert first is not None and second is not None and one.acquire() is None
    HostSlots.release(first)
    again = two.acquire()
    assert again is not None
    HostSlots.release(again)
    HostSlots.release(second)
    HostSlots.release(None)


def test_a_slot_directory_that_is_a_link_or_a_file_is_not_used(tmp_path: Path) -> None:
    (tmp_path / "real").mkdir()
    (tmp_path / "link").symlink_to(tmp_path / "real")
    (tmp_path / "file").write_text("x")
    assert HostSlots(tmp_path / "link", 2).acquire() is None
    assert HostSlots(tmp_path / "file", 2).acquire() is None


def test_a_slot_file_that_is_a_link_is_not_opened(tmp_path: Path) -> None:
    slots = HostSlots(tmp_path / "s", 2)
    (tmp_path / "s" / "slot-0").symlink_to(tmp_path / "target")
    assert slots.acquire() is None and not (tmp_path / "target").exists()


def test_host_slots_use_the_ingest_temp_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "ingest_temp_dir", str(tmp_path))
    handle = slots_module.host_slots(1).acquire()
    HostSlots.release(handle)
    directory = tmp_path / f"rudix-page-slots-{os.getuid()}"
    assert handle is not None and directory.stat().st_mode & 0o777 == 0o700


def _cgroup(root: Path, files: dict[str, str]) -> Path:
    for name, value in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(value + "\n")
    return root


@pytest.mark.parametrize(
    ("files", "expected"),
    [
        ({"cpu.max": "200000 100000"}, 2),
        ({"cpu.max": "50000 100000"}, 1),
        ({"cpu.max": "max 100000"}, 8),
        ({"cpu/cpu.cfs_quota_us": "300000", "cpu/cpu.cfs_period_us": "100000"}, 3),
        ({"cpu/cpu.cfs_quota_us": "-1", "cpu/cpu.cfs_period_us": "100000"}, 8),
        ({}, 8),
    ],
)
def test_cpu_limit_reads_the_container_quota(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, files: dict[str, str], expected: int
) -> None:
    monkeypatch.setattr(os, "sched_getaffinity", lambda _: set(range(8)), raising=False)
    assert slots_module.cpu_limit(_cgroup(tmp_path, files)) == expected


def test_cpu_limit_without_affinity(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delattr(os, "sched_getaffinity", raising=False)
    monkeypatch.setattr(os, "cpu_count", lambda: None)
    assert slots_module.cpu_limit(tmp_path) == 1


def test_memory_limit_is_the_smaller_of_machine_and_container(tmp_path: Path) -> None:
    machine = slots_module.memory_limit_mb(tmp_path)
    limited = _cgroup(tmp_path / "v2", {"memory.max": str(512 * 1024 * 1024)})
    assert machine > 512 and slots_module.memory_limit_mb(limited) == 512
    unlimited = _cgroup(tmp_path / "v1", {"memory/memory.limit_in_bytes": "9" * 18})
    assert slots_module.memory_limit_mb(unlimited) == machine


@pytest.mark.parametrize(
    ("budget", "cpus", "memory", "expected"),
    [(7, 1, 100, 7), (None, 8, 4096, 6), (None, 2, 65_536, 2), (None, 8, 600, 1)],
)
def test_host_budget(
    monkeypatch: pytest.MonkeyPatch, budget: int | None, cpus: int, memory: float, expected: int
) -> None:
    monkeypatch.setattr(settings, "ingest_cpu_budget", budget)
    monkeypatch.setattr(settings, "ingest_memory_ceiling_mb", 512)
    monkeypatch.setattr(settings, "worker_pool_ingest_concurrency", 2)
    monkeypatch.setattr(slots_module, "cpu_limit", lambda: cpus)
    monkeypatch.setattr(slots_module, "memory_limit_mb", lambda: memory)
    assert slots_module.host_budget() == expected
