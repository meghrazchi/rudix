"""Compaction of dead worker children's multiprocess metric files (0.9.0, D1).

Real child interpreters write the files (``metrics_support.run_child``, every app metric
touched once); the scrape before and after compaction must be identical, and the file count
must stop growing. The file format is pinned against the installed prometheus-client.
"""

from __future__ import annotations

import os
from importlib.metadata import version
from pathlib import Path
from typing import Any

from tests import metrics_support

metrics_support.ensure_env()

import pytest  # noqa: E402
from prometheus_client import CollectorRegistry  # noqa: E402
from prometheus_client.mmap_dict import MmapedDict, mmap_key  # noqa: E402

from app.core.metrics_server import build_scrape_registry, make_metrics_app, scrape_lock  # noqa: E402
from app.workers import metrics_compaction as mc  # noqa: E402

_run_child = metrics_support.run_child


def _scrape(path: Path) -> dict[tuple[str, tuple[tuple[str, str], ...]], float]:
    registry = build_scrape_registry(CollectorRegistry(), str(path))
    samples: dict[tuple[str, tuple[tuple[str, str], ...]], float] = {}
    for family in registry.collect():
        for sample in family.samples:
            if not sample.name.startswith("rudix_") and not sample.name.startswith("test_"):
                continue
            samples[(sample.name, tuple(sorted(sample.labels.items())))] = sample.value
    return samples


def _db_files(path: Path) -> list[str]:
    return sorted(p.name for p in path.glob("*.db"))


def test_pinned_prometheus_client_version() -> None:
    # The archive relies on MmapedDict and the <type>_<id>.db naming of this release.
    assert version("prometheus-client") == "0.26.0"


@pytest.mark.timeout(120)  # four child interpreters import the app; slow on a loaded host
def test_compaction_keeps_totals_and_bounds_the_file_count(tmp_path: Path) -> None:
    for value in (1.0, 2.0, 5.0):
        _run_child(tmp_path, value)
    before = _scrape(tmp_path)
    files_before = _db_files(tmp_path)
    result = mc.compact_dead_files(str(tmp_path))
    assert result.merged_files > 0
    assert _scrape(tmp_path) == before
    files_after = _db_files(tmp_path)
    assert len(files_after) < len(files_before)
    for prefix in mc.SUMMED_TYPES[:2]:
        assert f"{prefix}_archive.db" in files_after
    assert not [
        name for name in files_after if name.startswith("counter_") and "archive" not in name
    ]

    # A later child: its files are merged into the same archives; the count stays bounded.
    _run_child(tmp_path, 3.0)
    with_new = _scrape(tmp_path)
    mc.compact_dead_files(str(tmp_path))
    assert _scrape(tmp_path) == with_new
    counter_key = next(k for k in with_new if k[0] == "rudix_beat_heartbeats_total")
    assert with_new[counter_key] == 4.0
    assert len(_db_files(tmp_path)) <= len(files_after) + 3  # only the live* gauge files grow
    # Nothing left to do: idempotent.
    assert mc.compact_dead_files(str(tmp_path)).merged_files == 0
    assert _scrape(tmp_path) == with_new


def _write(path: Path, name: str, entries: list[tuple[str, float, float]]) -> None:
    db = MmapedDict(str(path / name))
    for key, value, timestamp in entries:
        db.write_value(key, value, timestamp)
    db.close()


def _key(sample: str, labels: dict[str, str] | None = None) -> str:
    labels = labels or {}
    return mmap_key("test_metric", sample, list(labels), list(labels.values()), "help")


def test_summary_gauge_modes_created_and_live_processes(tmp_path: Path) -> None:
    alive = {200}
    _write(tmp_path, "summary_100.db", [(_key("test_metric_sum"), 2.0, 0.0)])
    _write(tmp_path, "summary_101.db", [(_key("test_metric_sum"), 3.0, 0.0)])
    _write(tmp_path, "summary_200.db", [(_key("test_metric_sum"), 7.0, 0.0)])  # alive
    _write(tmp_path, "counter_100.db", [(_key("test_metric_created"), 50.0, 0.0)])
    _write(tmp_path, "counter_101.db", [(_key("test_metric_created"), 40.0, 0.0)])
    _write(tmp_path, "gauge_max_100.db", [(_key("test_metric"), 4.0, 0.0)])
    _write(tmp_path, "gauge_max_101.db", [(_key("test_metric"), 9.0, 0.0)])
    _write(tmp_path, "gauge_min_100.db", [(_key("test_metric"), 4.0, 0.0)])
    _write(tmp_path, "gauge_min_101.db", [(_key("test_metric"), 1.0, 0.0)])
    _write(tmp_path, "gauge_sum_100.db", [(_key("test_metric"), 4.0, 0.0)])
    _write(tmp_path, "gauge_sum_101.db", [(_key("test_metric"), 1.0, 0.0)])
    _write(tmp_path, "gauge_mostrecent_100.db", [(_key("test_metric"), 4.0, 20.0)])
    _write(tmp_path, "gauge_mostrecent_101.db", [(_key("test_metric"), 1.0, 10.0)])
    _write(tmp_path, "gauge_all_100.db", [(_key("test_metric"), 4.0, 0.0)])
    _write(tmp_path, "gauge_livesum_100.db", [(_key("test_metric"), 4.0, 0.0)])
    (tmp_path / "counter_notapid.db").write_bytes(b"")

    result = mc.compact_dead_files(str(tmp_path), own_pid=1, alive=lambda pid: pid in alive)
    assert result.merged_files == 12

    def values(name: str) -> dict[str, tuple[float, float]]:
        return {
            str(k): (v, t)
            for k, v, t, _ in MmapedDict.read_all_values_from_file(str(tmp_path / name))
        }

    assert values("summary_archive.db") == {_key("test_metric_sum"): (5.0, 0.0)}
    assert values("counter_archive.db") == {_key("test_metric_created"): (40.0, 0.0)}
    assert values("gauge_max_archive.db")[_key("test_metric")][0] == 9.0
    assert values("gauge_min_archive.db")[_key("test_metric")][0] == 1.0
    assert values("gauge_sum_archive.db")[_key("test_metric")][0] == 5.0
    assert values("gauge_mostrecent_archive.db")[_key("test_metric")] == (4.0, 20.0)
    remaining = set(_db_files(tmp_path))
    assert {"summary_200.db", "gauge_all_100.db", "gauge_livesum_100.db"} <= remaining
    assert "counter_notapid.db" in remaining
    assert not [n for n in os.listdir(tmp_path) if n.endswith(".tmp")]

    # mostrecent keeps the newer archive value against an older dead file.
    _write(tmp_path, "gauge_mostrecent_102.db", [(_key("test_metric"), 8.0, 5.0)])
    mc.compact_dead_files(str(tmp_path), own_pid=1, alive=lambda pid: pid in alive)
    assert values("gauge_mostrecent_archive.db")[_key("test_metric")] == (4.0, 20.0)


def test_own_pid_is_never_compacted(tmp_path: Path) -> None:
    _write(tmp_path, f"counter_{os.getpid()}.db", [(_key("test_metric_total"), 1.0, 0.0)])
    assert mc.compact_dead_files(str(tmp_path), alive=lambda _pid: False).merged_files == 0


def test_pid_alive() -> None:
    assert mc.pid_alive(os.getpid())
    assert not mc.pid_alive(2**22 + 12345)


def test_pid_alive_permission_error(monkeypatch: pytest.MonkeyPatch) -> None:
    def denied(_pid: int, _sig: int) -> None:
        raise PermissionError

    monkeypatch.setattr(mc.os, "kill", denied)
    assert mc.pid_alive(1)


def test_sample_name_tolerates_bad_keys() -> None:
    assert mc._sample_name("not json") == ""


def test_compactor_thread_runs_and_stops(tmp_path: Path) -> None:
    _write(tmp_path, "counter_999999.db", [(_key("test_metric_total"), 2.0, 0.0)])
    compactor = mc.start_compactor(str(tmp_path), enabled=True, interval=0.01)
    assert compactor is not None
    try:
        for _ in range(200):
            if (tmp_path / "counter_archive.db").exists():
                break
            compactor._stop.wait(0.01)
    finally:
        compactor.stop()
    assert (tmp_path / "counter_archive.db").exists()
    assert mc.start_compactor(str(tmp_path), enabled=False) is None
    assert mc.start_compactor(None, enabled=True) is None


def test_run_once_logs_and_survives_errors(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    def broken(_path: str) -> Any:
        raise OSError("disk")

    monkeypatch.setattr(mc, "compact_dead_files", broken)
    result = mc.Compactor(str(tmp_path)).run_once()
    assert result.merged_files == 0
    assert any(r.getMessage() == "worker.metrics_compaction_failed" for r in caplog.records)


def test_scrape_waits_for_the_compaction_lock(tmp_path: Path) -> None:
    app = make_metrics_app(CollectorRegistry(), require_auth=False, expected_token=None)
    assert mc.compaction_lock is scrape_lock
    responses: list[str] = []

    def start_response(status: str, _headers: list[tuple[str, str]]) -> None:
        responses.append(status)

    assert scrape_lock.acquire(timeout=1)
    import threading

    done = threading.Event()

    def scrape() -> None:
        app({"PATH_INFO": "/metrics", "REQUEST_METHOD": "GET"}, start_response)
        done.set()

    thread = threading.Thread(target=scrape)
    thread.start()
    assert not done.wait(0.1)
    scrape_lock.release()
    assert done.wait(5)
    thread.join()
    assert responses == ["200 OK"]


def test_worker_ready_starts_the_compactor_only_in_multiprocess_mode(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from app.core.config import settings
    from app.workers import celery_app

    calls: list[tuple[str | None, bool]] = []
    monkeypatch.setattr(
        mc, "start_compactor", lambda path, *, enabled: calls.append((path, enabled))
    )
    monkeypatch.setenv("PROMETHEUS_MULTIPROC_DIR", str(tmp_path))
    monkeypatch.setattr(settings, "worker_metrics_multiprocess", True)
    celery_app._start_metrics_compactor()
    monkeypatch.setattr(settings, "worker_metrics_multiprocess", False)
    celery_app._start_metrics_compactor()
    assert calls == [(str(tmp_path), True), (None, True)]


def test_setting_default() -> None:
    from app.core.settings.observability import ObservabilitySettings

    assert ObservabilitySettings().worker_metrics_compact_dead_files is True
