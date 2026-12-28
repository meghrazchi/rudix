"""CPU slots shared by the tasks of one host, and the budget derived from its limits."""

from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace

import pytest
from celery.signals import celeryd_after_setup  # type: ignore[import-untyped]

import app.workers.celery_app  # noqa: F401 - connects the signal handlers
from app.core.config import settings
from app.workers.ingestion.page_workers import slots as slots_module
from app.workers.ingestion.page_workers.slots import HostSlots


def test_a_waiting_process_is_visible_until_it_is_released(tmp_path: Path) -> None:
    slots, other = HostSlots(tmp_path / "s", 1), HostSlots(tmp_path / "s", 1)
    assert not slots.contended()
    waiting = [other.announce(), slots.announce()]
    assert None not in waiting and slots.contended()
    HostSlots.release(waiting[0])
    assert slots.contended()
    HostSlots.release(waiting[1])
    assert not slots.contended()


def test_waiting_without_usable_lock_files(tmp_path: Path) -> None:
    (tmp_path / "file").write_text("x")
    broken = HostSlots(tmp_path / "file", 1)
    assert broken.announce() is None and not broken.contended()
    slots = HostSlots(tmp_path / "s", 1)
    (tmp_path / "s" / "waiting").symlink_to(tmp_path / "target")
    assert slots.announce() is None and not slots.contended()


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
    monkeypatch.delenv(slots_module.POOL_SIZE_ENV, raising=False)
    assert slots_module.host_budget() == expected


@pytest.mark.parametrize(("size", "expected"), [("6", 2), ("2", 6), ("0", 6), ("many", 6)])
def test_host_budget_counts_the_processes_of_this_worker(
    monkeypatch: pytest.MonkeyPatch, size: str, expected: int
) -> None:
    monkeypatch.setattr(settings, "ingest_cpu_budget", None)
    monkeypatch.setattr(settings, "ingest_memory_ceiling_mb", 512)
    monkeypatch.setattr(settings, "worker_pool_ingest_concurrency", 2)
    monkeypatch.setattr(slots_module, "cpu_limit", lambda: 8)
    monkeypatch.setattr(slots_module, "memory_limit_mb", lambda: 4096)
    monkeypatch.setenv(slots_module.POOL_SIZE_ENV, size)
    assert slots_module.host_budget() == expected


@pytest.mark.parametrize(
    ("concurrency", "autoscale", "expected"), [(6, None, "6"), (2, 9, "9"), (None, None, "1")]
)
def test_the_worker_publishes_its_pool_size(
    monkeypatch: pytest.MonkeyPatch, concurrency: int | None, autoscale: int | None, expected: str
) -> None:
    monkeypatch.setenv(slots_module.POOL_SIZE_ENV, "")
    worker = SimpleNamespace(concurrency=concurrency, max_concurrency=autoscale)
    celeryd_after_setup.send(sender="worker@host", instance=worker, conf=None)
    assert os.environ[slots_module.POOL_SIZE_ENV] == expected
