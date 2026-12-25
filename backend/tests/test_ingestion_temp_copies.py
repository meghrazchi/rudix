"""Local document copies: locked while in use, and removed after their worker was killed."""

from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from app.core.config import settings
from app.workers import celery_app
from app.workers.ingestion import temp_files
from app.workers.time_limits import longest_hard_limit


@pytest.fixture(autouse=True)
def folder(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    monkeypatch.setattr(settings, "ingest_temp_dir", str(tmp_path))
    return tmp_path


def _age(path: Path, seconds: float) -> Path:
    when = time.time() - seconds
    os.utime(path, (when, when), follow_symlinks=False)
    return path


def _file(folder: Path, name: str, age: float) -> Path:
    path = folder / name
    path.write_text("x")
    return _age(path, age)


def test_the_longest_task_is_the_age_limit() -> None:
    assert longest_hard_limit(settings) == 1620


def test_the_copy_of_a_killed_worker_is_removed_and_one_in_use_is_kept(folder: Path) -> None:
    code = f"""
import time
from app.core.config import settings
from app.workers.ingestion.temp_files import temporary_copy
settings.ingest_temp_dir = {str(folder)!r}
with temporary_copy() as (path, handle):
    handle.write(b"text")
    handle.flush()
    print(path, flush=True)
    time.sleep(60)
"""
    worker = subprocess.Popen(
        [sys.executable, "-c", code],
        stdout=subprocess.PIPE,
        text=True,
        cwd=Path(__file__).parents[1],
    )
    assert worker.stdout is not None
    copy = _age(Path(worker.stdout.readline().strip()), 10_000)
    assert temp_files.remove_stale_copies() == 0 and copy.exists()  # old, but in use
    worker.kill()
    worker.wait()
    worker.stdout.close()
    assert copy.exists()
    celery_app._remove_stale_copies()
    assert not copy.exists()


def test_only_old_files_of_this_kind_and_user_are_removed(
    folder: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    other = _file(folder, "customer.pdf", 10_000)
    recent = _file(folder, "rudix-ingest-recent", 1_000)
    target = _file(folder, "target", 10_000)
    link = folder / "rudix-ingest-link"
    link.symlink_to(target)
    _age(link, 10_000)
    (folder / "rudix-ingest-folder").mkdir()
    _age(folder / "rudix-ingest-folder", 10_000)
    stale = _file(folder, "rudix-ingest-stale", 10_000)
    with monkeypatch.context() as patch:
        patch.setattr(temp_files.os, "getuid", lambda: os.geteuid() + 1)
        assert temp_files.remove_stale_copies() == 0 and stale.exists()
    assert temp_files.remove_stale_copies() == 1
    assert not stale.exists()
    assert all(path.exists() for path in (other, recent, target, link))
    assert (folder / "rudix-ingest-folder").is_dir()


def test_a_failing_cleanup_does_not_stop_the_worker(
    monkeypatch: pytest.MonkeyPatch, folder: Path
) -> None:
    monkeypatch.setattr(settings, "ingest_temp_dir", str(folder / "missing"))
    with pytest.raises(FileNotFoundError):
        temp_files.remove_stale_copies()
    celery_app._remove_stale_copies()


def test_a_copy_is_private_and_removed_after_use(folder: Path) -> None:
    with temp_files.temporary_copy() as (path, _):
        assert path.stat().st_mode & 0o777 == 0o600 and path.parent == folder
    assert list(folder.iterdir()) == []
