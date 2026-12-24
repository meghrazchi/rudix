"""The CPU budget that all ingestion tasks of one host (container) share.

A slot is an advisory lock on one of N files. The kernel drops the lock when the process
holding it dies, so a killed worker never leaks a slot. Every task always runs one page at a
time without waiting; only the processes beyond that first one need a slot, and they give it
back after each batch of pages. A second document therefore slows a large one down within a
page or two, and no document waits for another one to finish.
"""

from __future__ import annotations

import fcntl
import math
import os
import stat
import tempfile
from pathlib import Path

from app.core.config import settings
from app.core.logging import get_logger

logger = get_logger("worker.ingestion")

_CGROUP = Path("/sys/fs/cgroup")
_MIB = 1024 * 1024


def _read(path: Path) -> str:
    try:
        return path.read_text().strip()
    except OSError:
        return ""


def cpu_limit(cgroup: Path = _CGROUP) -> int:
    """CPUs this process may use: affinity, reduced by the container's CPU quota."""
    affinity = getattr(os, "sched_getaffinity", None)
    cpus = len(affinity(0)) if affinity is not None else os.cpu_count() or 1
    quota, _, period = _read(cgroup / "cpu.max").partition(" ")
    if not quota:  # cgroup v1
        quota = _read(cgroup / "cpu" / "cpu.cfs_quota_us")
        period = _read(cgroup / "cpu" / "cpu.cfs_period_us")
    if quota.isdigit() and period.isdigit() and int(period) > 0:
        cpus = min(cpus, max(1, math.floor(int(quota) / int(period))))
    return max(1, cpus)


def memory_limit_mb(cgroup: Path = _CGROUP) -> float:
    """The container's memory limit, or the machine's memory when there is none."""
    total = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
    for path in (cgroup / "memory.max", cgroup / "memory" / "memory.limit_in_bytes"):
        value = _read(path)
        if value.isdigit():
            total = min(total, int(value))
    return total / _MIB


def host_budget() -> int:
    """``INGEST_CPU_BUDGET``, or the CPU limit reduced to what the memory limit can hold.

    Each page process is accounted with ``INGEST_MEMORY_CEILING_MB``, after the same amount
    for every process of the ingest pool.
    """
    if settings.ingest_cpu_budget is not None:
        return settings.ingest_cpu_budget
    ceiling = settings.ingest_memory_ceiling_mb
    reserved = settings.worker_pool_ingest_concurrency * ceiling
    return max(1, min(cpu_limit(), int((memory_limit_mb() - reserved) // ceiling)))


class HostSlots:
    """``count`` slots as lock files in a directory only this user can write."""

    def __init__(self, directory: Path, count: int) -> None:
        self._directory = directory
        self._count = count
        self._usable = self._prepare()

    def _prepare(self) -> bool:
        try:
            self._directory.mkdir(mode=0o700, parents=True, exist_ok=True)
            info = self._directory.lstat()
        except OSError:
            info = None
        if info is not None and stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid():
            return True
        # Without coordination only the first process of each task runs.
        logger.warning("ingestion.page_slots_unavailable")
        return False

    def acquire(self) -> int | None:
        """A locked file descriptor, or None when every slot is taken."""
        if not self._usable:
            return None
        for index in range(self._count):
            try:
                handle = os.open(
                    self._directory / f"slot-{index}", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600
                )
            except OSError:
                return None
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                os.close(handle)
                continue
            return handle
        return None

    @staticmethod
    def release(handle: int | None) -> None:
        if handle is not None:
            os.close(handle)


def host_slots(count: int) -> HostSlots:
    base = settings.ingest_temp_dir or tempfile.gettempdir()
    return HostSlots(Path(base) / f"rudix-page-slots-{os.getuid()}", count)
