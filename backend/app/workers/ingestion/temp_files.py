"""Local copies of source documents, and the ones a killed worker left behind.

A copy is locked while its task uses it. The kernel drops the lock with the process, so a file
that is old and not locked has no owner; ``remove_stale_copies`` deletes those when a worker
starts.
"""

from __future__ import annotations

import fcntl
import os
import stat
import tempfile
import time
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from pathlib import Path
from typing import IO

from app.core.config import settings
from app.core.logging import get_logger
from app.workers.time_limits import longest_hard_limit

logger = get_logger("worker.ingestion")

PREFIX = "rudix-ingest-"


@contextmanager
def temporary_copy() -> Iterator[tuple[Path, IO[bytes]]]:
    """An empty private file (mode 0600), locked and open until the block ends, then removed.

    ``OSError`` when it cannot be created.
    """
    handle = tempfile.NamedTemporaryFile(prefix=PREFIX, dir=settings.ingest_temp_dir, delete=False)
    path = Path(handle.name)
    try:
        # Without lock support the age limit alone protects the file.
        with suppress(OSError):
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield path, handle
    finally:
        path.unlink(missing_ok=True)
        with suppress(OSError):  # unwritten data of a full disk
            handle.close()


def remove_stale_copies() -> int:
    """Delete copies older than any task can run and without an owner; returns the count."""
    oldest = time.time() - longest_hard_limit(settings)
    removed = failed = 0
    directory = settings.ingest_temp_dir or tempfile.gettempdir()
    with os.scandir(directory) as entries:
        for entry in entries:
            if not entry.name.startswith(PREFIX):
                continue
            try:
                removed += _remove_if_stale(Path(entry.path), oldest)
            except OSError:  # in use, or removed by another worker meanwhile
                failed += 1
    if removed or failed:
        logger.info("ingestion.stale_copies_removed", removed=removed, kept=failed)
    return removed


def _remove_if_stale(path: Path, oldest: float) -> bool:
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mtime > oldest:
        return False
    handle = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    try:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        path.unlink()
    finally:
        os.close(handle)
    return True
