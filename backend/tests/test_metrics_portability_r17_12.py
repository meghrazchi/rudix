"""Metrics of organization export and import runs (R17-12)."""

from __future__ import annotations

import asyncio
from collections.abc import Iterator

import pytest

from app.core import metrics_portability as mp


def _value(name: str, **labels: str) -> float:
    return mp.registry.get_sample_value(name, labels) or 0.0


def _jobs(kind: str, outcome: str) -> float:
    return _value("rudix_portability_jobs_total", kind=kind, outcome=outcome)


@pytest.fixture
def enabled(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr(mp, "is_metrics_enabled", lambda: True)
    yield


def test_priming_creates_zero_series() -> None:
    mp.prime_portability_metrics()
    for kind in mp.PORTABILITY_KINDS:
        assert _jobs(kind, "failed") >= 0
        assert (
            mp.registry.get_sample_value(
                "rudix_portability_jobs_total", {"kind": kind, "outcome": "failed"}
            )
            is not None
        )


@pytest.mark.parametrize(
    ("result", "outcome"),
    [
        ("completed", "completed"),
        ("validated", "completed"),
        ("failed", "failed"),
        ("validation_failed", "failed"),
    ],
)
def test_track_job_counts_the_returned_outcome(enabled: None, result: str, outcome: str) -> None:
    @mp.track_job("export")
    async def run(value: str) -> str:
        return value

    before = _jobs("export", outcome)
    count_before = _value(
        "rudix_portability_stage_duration_seconds_count", kind="export", stage="total"
    )
    assert asyncio.run(run(result)) == result
    assert _jobs("export", outcome) == before + 1
    assert (
        _value("rudix_portability_stage_duration_seconds_count", kind="export", stage="total")
        == count_before + 1
    )


@pytest.mark.parametrize("result", ["busy", "skipped"])
def test_track_job_ignores_runs_that_did_not_start(enabled: None, result: str) -> None:
    @mp.track_job("import_apply")
    async def run() -> str:
        return result

    before = [_jobs("import_apply", o) for o in ("completed", "failed", "cancelled")]
    assert asyncio.run(run()) == result
    assert before == [_jobs("import_apply", o) for o in ("completed", "failed", "cancelled")]


def test_track_job_counts_an_exception_as_failed(enabled: None) -> None:
    @mp.track_job("import_validate")
    async def run() -> str:
        raise RuntimeError("boom")

    before = _jobs("import_validate", "failed")
    with pytest.raises(RuntimeError):
        asyncio.run(run())
    assert _jobs("import_validate", "failed") == before + 1


def test_track_job_counts_a_cancelled_task(enabled: None) -> None:
    @mp.track_job("export")
    async def run() -> str:
        raise asyncio.CancelledError

    before = _jobs("export", "cancelled")
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(run())
    assert _jobs("export", "cancelled") == before + 1


def test_stage_timer_observes_each_stage_once(enabled: None) -> None:
    timer = mp.StageTimer("export")
    name = "rudix_portability_stage_duration_seconds_count"
    before = _value(name, kind="export", stage="tables")
    timer.finish()  # nothing started: no observation
    timer.enter("tables")
    timer.enter("uploading")
    timer.finish()
    timer.finish()
    assert _value(name, kind="export", stage="tables") == before + 1


def test_record_volume_counts_positive_values_only(enabled: None) -> None:
    rows = _value("rudix_portability_rows_total", kind="import_apply")
    data = _value("rudix_portability_bytes_total", kind="import_apply")
    mp.record_volume("import_apply", rows=0, nbytes=0)
    mp.record_volume("import_apply", rows=5, nbytes=7)
    assert _value("rudix_portability_rows_total", kind="import_apply") == rows + 5
    assert _value("rudix_portability_bytes_total", kind="import_apply") == data + 7


def test_nothing_is_recorded_when_metrics_are_disabled(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(mp, "is_metrics_enabled", lambda: False)
    before = _jobs("export", "completed")
    mp.record_job("export", "completed")
    mp.record_stage("export", "x", 1.0)
    mp.record_volume("export", rows=1, nbytes=1)
    assert _jobs("export", "completed") == before


def test_recording_never_raises(enabled: None, monkeypatch: pytest.MonkeyPatch) -> None:
    class Broken:
        def labels(self, **_: str) -> None:
            raise RuntimeError("broken")

    monkeypatch.setattr(mp, "PORTABILITY_JOBS_TOTAL", Broken())
    monkeypatch.setattr(mp, "PORTABILITY_STAGE_SECONDS", Broken())
    monkeypatch.setattr(mp, "PORTABILITY_ROWS_TOTAL", Broken())
    mp.record_job("export", "failed")
    mp.record_stage("export", "x", 1.0)
    mp.record_volume("export", rows=1)
