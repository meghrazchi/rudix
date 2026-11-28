"""Compaction of dead worker children's multiprocess metric files (0.9.0, D1).

In multiprocess mode (R08-09) every prefork child writes ``<type>_<pid>.db`` files to
``PROMETHEUS_MULTIPROC_DIR``. ``mark_process_dead`` removes only the ``live*`` gauge files of
an exiting child; its counter, histogram, summary, and other gauge files stay, so a worker
that recycles children (``--max-tasks-per-child``) grows the directory, and every scrape reads
more files, without bound.

The worker main process (``start_compactor``, started on ``worker_ready``) periodically
merges the files of processes that no longer exist into one archive file per type:
``counter_archive.db``, ``histogram_archive.db``, ``summary_archive.db``, and
``gauge_<mode>_archive.db`` for the ``max``/``min``/``sum``/``mostrecent`` modes. The archive
uses the prometheus-client multiprocess file format (``MmapedDict``, pinned against the
installed 0.26.0 by ``tests/test_metrics_compaction.py``) and the same keys, so
``MultiProcessCollector`` reads it like any other file: counters, buckets, sums, and counts
are summed; ``*_created`` samples keep the earliest value; gauges keep their mode's
aggregate. ``all``-mode gauges carry a ``pid`` label and are never merged.

Scrapes in the main process take :data:`compaction_lock` (``app/core/metrics_server.py``), so
no scrape sees the archive and its source files at the same time.
"""

from __future__ import annotations

import glob
import json
import logging
import os
import threading
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field

from prometheus_client.mmap_dict import MmapedDict

from app.core.metrics_server import scrape_lock

logger = logging.getLogger("worker.metrics_compaction")

ARCHIVE_ID = "archive"
SUMMED_TYPES: tuple[str, ...] = ("counter", "histogram", "summary")
GAUGE_MODES: tuple[str, ...] = ("max", "min", "sum", "mostrecent")
COMPACTION_INTERVAL_SECONDS = 60.0
compaction_lock = scrape_lock

PidAlive = Callable[[int], bool]


@dataclass
class CompactionResult:
    merged_files: int = 0
    archives: list[str] = field(default_factory=list)


def pid_alive(pid: int) -> bool:
    """True when a process with ``pid`` exists (signal 0 checks without signalling)."""
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _prefixes() -> list[str]:
    return [*SUMMED_TYPES, *(f"gauge_{mode}" for mode in GAUGE_MODES)]


def _pid_of(path: str, prefix: str) -> int | None:
    stem = os.path.basename(path)[len(prefix) + 1 : -len(".db")]
    return int(stem) if stem.isdigit() else None


def dead_files(path: str, prefix: str, *, own_pid: int, alive: PidAlive = pid_alive) -> list[str]:
    """``<prefix>_<pid>.db`` files of processes that are not running (never ``own_pid``)."""
    found: list[str] = []
    for candidate in sorted(glob.glob(os.path.join(path, f"{prefix}_*.db"))):
        pid = _pid_of(candidate, prefix)
        if pid is None or pid == own_pid or alive(pid):
            continue
        found.append(candidate)
    return found


def _sample_name(key: str) -> str:
    try:
        return str(json.loads(key)[1])
    except (ValueError, IndexError, TypeError):
        return ""


def _combine(
    prefix: str, current: tuple[float, float] | None, value: float, timestamp: float, key: str
) -> tuple[float, float]:
    if current is None:
        return value, timestamp
    old_value, old_timestamp = current
    if prefix in SUMMED_TYPES:
        if _sample_name(key).endswith("_created"):
            return min(old_value, value), old_timestamp
        return old_value + value, max(old_timestamp, timestamp)
    mode = prefix.split("_", 1)[1]
    if mode == "max":
        return max(old_value, value), old_timestamp
    if mode == "min":
        return min(old_value, value), old_timestamp
    if mode == "sum":
        return old_value + value, old_timestamp
    # mostrecent: the value with the latest timestamp.
    return (value, timestamp) if timestamp >= old_timestamp else current


def merge_values(prefix: str, files: Iterable[str]) -> dict[str, tuple[float, float]]:
    """Raw ``key -> (value, timestamp)`` of ``files`` combined for the file type ``prefix``."""
    merged: dict[str, tuple[float, float]] = {}
    for path in files:
        for key, value, timestamp, _pos in MmapedDict.read_all_values_from_file(path):
            merged[key] = _combine(prefix, merged.get(key), value, timestamp, key)
    return merged


def _write_archive(path: str, prefix: str, values: dict[str, tuple[float, float]]) -> str:
    archive = os.path.join(path, f"{prefix}_{ARCHIVE_ID}.db")
    # Not ``*.db`` while it is written, so a scrape in another process never reads it half
    # done; ``os.replace`` then swaps it in atomically.
    temporary = os.path.join(path, f".{prefix}_{ARCHIVE_ID}.{os.getpid()}.tmp")
    output = MmapedDict(temporary)
    try:
        for key in sorted(values):
            value, timestamp = values[key]
            output.write_value(key, value, timestamp)
    finally:
        output.close()
    os.replace(temporary, archive)
    return archive


def compact_dead_files(
    path: str, *, own_pid: int | None = None, alive: PidAlive = pid_alive
) -> CompactionResult:
    """Merge the dead processes' files in ``path`` into the archive files; idempotent."""
    result = CompactionResult()
    me = os.getpid() if own_pid is None else own_pid
    with compaction_lock:
        for prefix in _prefixes():
            sources = dead_files(path, prefix, own_pid=me, alive=alive)
            if not sources:
                continue
            archive = os.path.join(path, f"{prefix}_{ARCHIVE_ID}.db")
            inputs = [archive, *sources] if os.path.exists(archive) else sources
            written = _write_archive(path, prefix, merge_values(prefix, inputs))
            for source in sources:
                os.remove(source)
            result.merged_files += len(sources)
            result.archives.append(os.path.basename(written))
    if result.merged_files:
        logger.info(
            "worker.metrics_compacted",
            extra={"merged_files": result.merged_files, "archives": result.archives},
        )
    return result


class Compactor:
    """Daemon thread that runs :func:`compact_dead_files` every ``interval`` seconds."""

    def __init__(self, path: str, interval: float = COMPACTION_INTERVAL_SECONDS) -> None:
        self.path = path
        self.interval = interval
        self._stop = threading.Event()
        self._thread = threading.Thread(
            target=self._run, name="rudix-metrics-compactor", daemon=True
        )

    def start(self) -> Compactor:
        self._thread.start()
        return self

    def run_once(self) -> CompactionResult:
        try:
            return compact_dead_files(self.path)
        except Exception as exc:
            logger.warning("worker.metrics_compaction_failed", extra={"error": type(exc).__name__})
            return CompactionResult()

    def _run(self) -> None:
        self.run_once()
        while not self._stop.wait(self.interval):
            self.run_once()

    def stop(self, timeout: float = 5.0) -> None:
        self._stop.set()
        if self._thread.is_alive():
            self._thread.join(timeout)


def start_compactor(
    path: str | None, *, enabled: bool, interval: float = COMPACTION_INTERVAL_SECONDS
) -> Compactor | None:
    """Start the compactor for the multiprocess directory ``path``; None when off."""
    if not enabled or not path:
        return None
    return Compactor(path, interval).start()
