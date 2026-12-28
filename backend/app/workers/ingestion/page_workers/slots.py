"""The CPU budget that all ingestion tasks of one host (container) share.

A slot is an advisory lock on one of N files. The kernel drops the lock when the process
holding it dies, so a killed worker never leaks a slot. Every task always runs one page at a
time without waiting; only the processes beyond that first one need a slot, and they give it
back after each batch of pages. A process that had a slot for a while leaves it to a waiting
one, so a second document gets a share of the budget within a batch or two, and no document
waits for another one to finish.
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
_WAITING = "waiting"
# How often a process without a slot looks for one.
SLOT_POLL_SECONDS = 0.05
# Processes of this worker, set by its main process (``app/workers/celery_app.py``).
POOL_SIZE_ENV = "RUDIX_WORKER_POOL_SIZE"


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


def pool_size() -> int:
    """Processes of this worker's pool. A worker started without the pool module (the
    development and integration Compose files) has one per CPU, whatever the settings say."""
    value = os.environ.get(POOL_SIZE_ENV, "")
    size = int(value) if value.isdigit() else 0
    return size or settings.worker_pool_ingest_concurrency


def host_budget() -> int:
    """``INGEST_CPU_BUDGET``, or the CPU limit reduced to what the memory limit can hold.

    Each page process is accounted with ``INGEST_MEMORY_CEILING_MB``, after the same amount
    for every process of the worker's pool.
    """
    if settings.ingest_cpu_budget is not None:
        return settings.ingest_cpu_budget
    ceiling = settings.ingest_memory_ceiling_mb
    reserved = pool_size() * ceiling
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

    def _lock(self, name: str, mode: int) -> int | None:
        """The descriptor holding the lock, or None. ``OSError`` when the file is unusable."""
        flags = os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW
        handle = os.open(self._directory / name, flags, 0o600)
        try:
            fcntl.flock(handle, mode)
        except OSError:
            os.close(handle)
            return None
        return handle

    def acquire(self) -> int | None:
        """A locked file descriptor, or None when every slot is taken."""
        if not self._usable:
            return None
        for index in range(self._count):
            try:
                handle = self._lock(f"slot-{index}", fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                return None
            if handle is not None:
                return handle
        return None

    def announce(self) -> int | None:
        """Mark this caller as waiting for a slot until the descriptor is released."""
        if not self._usable:
            return None
        try:
            # Held exclusively only for the moment ``contended`` looks at it.
            return self._lock(_WAITING, fcntl.LOCK_SH)
        except OSError:
            return None

    def contended(self) -> bool:
        """True when someone on this host waits for a slot."""
        if not self._usable:
            return False
        try:
            handle = self._lock(_WAITING, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return False
        self.release(handle)
        return handle is None

    @staticmethod
    def release(handle: int | None) -> None:
        if handle is not None:
            os.close(handle)


def host_slots(count: int) -> HostSlots:
    base = settings.ingest_temp_dir or tempfile.gettempdir()
    return HostSlots(Path(base) / f"rudix-page-slots-{os.getuid()}", count)
