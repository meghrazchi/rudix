"""Ingest stage benchmark script and report (R15-01)."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from scripts import ingest_stage_benchmark as script
from scripts.docproc_corpus import benchmark, benchmark_report
from scripts.docproc_corpus.loop_lag import measure_loop_lag


def _summary(stage: str, wall: float) -> dict[str, Any]:
    return {
        "stage": stage,
        "unit": "page",
        "units": 10,
        "wall_s": wall,
        "cpu_s": wall,
        "units_per_s": 10 / wall,
        "peak_rss_added_mb": 1.5,
        "repeats": 3,
    }


def test_every_plan_row_has_a_stage() -> None:
    assert {s.plan_row for s in benchmark.STAGES} == set(range(1, 9))
    assert len({s.key for s in benchmark.STAGES}) == len(benchmark.STAGES)


def test_prepare_rejects_unknown_stage() -> None:
    with pytest.raises(ValueError, match="unknown stage"):
        benchmark.prepare("nope")


@pytest.mark.parametrize(
    "stage", ["hash", "language", "dlp", "normalize", "docx_txt_extract", "chunk", "pdf_text"]
)
def test_light_stages_measure_units(stage: str) -> None:
    measurement = benchmark.measure(stage, 2)
    assert len(measurement["runs"]) == 2
    assert measurement["runs"][0]["units"] > 0
    summary = benchmark.summarize(measurement)
    assert summary["repeats"] == 2
    assert summary["wall_s"] >= 0
    assert summary["peak_rss_added_mb"] >= 0


def test_summarize_handles_zero_wall_time() -> None:
    summary = benchmark.summarize(
        {
            "stage": "x",
            "unit": "page",
            "peak_rss_added_mb": 0.0,
            "runs": [{"wall_s": 0.0, "cpu_s": 0.0, "units": 5}],
        }
    )
    assert summary["units_per_s"] is None


def test_loop_lag_is_longer_inline_than_offloaded() -> None:
    import time

    lag = measure_loop_lag(lambda: time.sleep(0.15))
    assert lag["inline_max_gap_s"] >= 0.14
    assert lag["offloaded_max_gap_s"] < lag["inline_max_gap_s"]


def test_render_lists_ranking_skipped_rows_and_lag() -> None:
    summaries = [_summary("ocr", 4.0), _summary("dlp", 0.01), {"stage": "hash", "skipped": "boom"}]
    text = benchmark_report.render(
        "before",
        summaries,
        {"Machine": "test"},
        {"inline_max_gap_s": 1.0, "offloaded_max_gap_s": 0.1, "tick_s": 0.01},
    )
    assert "1. OCR" in text
    assert "skipped: boom" in text
    assert "On the event loop" in text
    no_lag = benchmark_report.render("after", summaries, {}, None)
    assert "Event-loop lag" not in no_lag


def test_splice_replaces_and_appends_blocks() -> None:
    first = benchmark_report.render("before", [_summary("ocr", 1.0)], {}, None)
    document = benchmark_report.splice("# Title\n", "before", first)
    assert document.count(benchmark_report.begin_marker("before")) == 1
    second = benchmark_report.render("before", [_summary("ocr", 2.0)], {}, None)
    replaced = benchmark_report.splice(document + "\nHand-written findings\n", "before", second)
    assert "Hand-written findings" in replaced
    assert replaced.count(benchmark_report.begin_marker("before")) == 1
    assert "2.0000" in replaced
    after_block = benchmark_report.render("after", [_summary("ocr", 1.0)], {}, None)
    after = benchmark_report.splice(replaced, "after", after_block)
    assert benchmark_report.begin_marker("after") in after


def test_environment_describes_the_machine(tmp_path: Path) -> None:
    manifest = tmp_path / "manifest.json"
    manifest.write_text("{}")
    env = benchmark_report.environment(manifest)
    assert env["Python"].startswith("3.")
    assert env["Corpus manifest"].startswith("sha256 ")


def test_run_stage_subprocess_reports_failures(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_run(command: list[str], **_: Any) -> subprocess.CompletedProcess[str]:
        assert command[1] == str(benchmark.SCRIPT)
        return subprocess.CompletedProcess(command, 1, stdout="", stderr="")

    monkeypatch.setattr(benchmark.subprocess, "run", fake_run)
    assert benchmark.run_stage_subprocess("hash", 1) == {
        "stage": "hash",
        "skipped": "worker failed (exit 1)",
    }

    def timeout(command: list[str], **_: Any) -> Any:
        raise subprocess.TimeoutExpired(command, 1)

    monkeypatch.setattr(benchmark.subprocess, "run", timeout)
    assert "timed out" in benchmark.run_stage_subprocess("hash", 1, timeout=1)["skipped"]


def test_run_stage_subprocess_parses_the_worker_line(monkeypatch: pytest.MonkeyPatch) -> None:
    payload = {
        "stage": "hash",
        "unit": "page",
        "peak_rss_added_mb": 0.0,
        "runs": [{"wall_s": 1.0, "cpu_s": 1.0, "units": 4}],
    }

    def fake_run(command: list[str], **_: Any) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(command, 0, stdout=f"noise\n{json.dumps(payload)}\n")

    monkeypatch.setattr(benchmark.subprocess, "run", fake_run)
    assert benchmark.run_stage_subprocess("hash", 1)["units_per_s"] == 4.0


def test_worker_mode_prints_one_json_line(capsys: pytest.CaptureFixture[str]) -> None:
    assert script.main(["--worker", "hash", "--repeats", "1"]) == 0
    assert json.loads(capsys.readouterr().out.splitlines()[-1])["stage"] == "hash"


def test_main_writes_and_updates_the_report(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(script, "run_stage_subprocess", lambda stage, repeats: _summary(stage, 1.0))
    output = tmp_path / "baseline.md"
    assert script.main(["--output", str(output), "--skip-loop-lag", "--stage", "ocr"]) == 0
    assert "ingest-benchmark:before:begin" in output.read_text()
    monkeypatch.setattr(
        script,
        "_loop_lag",
        lambda: {"inline_max_gap_s": 1.0, "offloaded_max_gap_s": 0.5, "tick_s": 0.01},
    )
    assert script.main(["--output", str(output), "--label", "after", "--stage", "hash"]) == 0
    text = output.read_text()
    assert "ingest-benchmark:after:begin" in text and "ingest-benchmark:before:begin" in text
    assert "wrote" in capsys.readouterr().out


def test_real_loop_lag_helper_runs_ocr_when_tesseract_exists() -> None:
    import fitz  # type: ignore[import-untyped]

    try:
        fitz.get_tessdata()
    except Exception:
        pytest.skip("Tesseract language data not installed")
    lag = script._loop_lag()
    assert lag is not None and lag["tick_s"] > 0
    assert sys.version_info >= (3, 12)
