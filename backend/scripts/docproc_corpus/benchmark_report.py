"""Markdown report of an ingest stage benchmark (1.5.0, R15-01)."""

from __future__ import annotations

import hashlib
import os
import platform
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from scripts.docproc_corpus.benchmark import STAGES, StageSpec

DEFAULT_OUTPUT = Path(__file__).resolve().parents[3] / "docs/roadmap/V1_5_0_INGEST_BASELINE.md"


def begin_marker(label: str) -> str:
    return f"<!-- ingest-benchmark:{label}:begin -->"


def end_marker(label: str) -> str:
    return f"<!-- ingest-benchmark:{label}:end -->"


def _cpu_model() -> str:
    try:
        out = subprocess.run(
            ["sysctl", "-n", "machdep.cpu.brand_string"],
            capture_output=True,
            text=True,
            check=False,
        ).stdout.strip()
    except OSError:
        out = ""
    return out or platform.processor() or platform.machine()


def environment(manifest_path: Path) -> dict[str, str]:
    import fitz  # type: ignore[import-untyped]
    import tiktoken

    digest = hashlib.sha256(manifest_path.read_bytes()).hexdigest()[:12]
    return {
        "Date (UTC)": datetime.now(UTC).strftime("%Y-%m-%d %H:%M"),
        "Machine": f"{_cpu_model()}, {os.cpu_count()} logical cores, {platform.system()}",
        "Python": platform.python_version(),
        "PyMuPDF": str(getattr(fitz, "version", ("?",))[0]),
        "tiktoken": getattr(tiktoken, "__version__", "?"),
        "Corpus manifest": f"sha256 {digest}",
    }


def _fmt(value: float | None, digits: int = 2) -> str:
    return "n/a" if value is None else f"{value:.{digits}f}"


def render(
    label: str,
    summaries: list[dict[str, Any]],
    env: dict[str, str],
    loop_lag: dict[str, float] | None,
) -> str:
    specs: dict[str, StageSpec] = {s.key: s for s in STAGES}
    measured = [s for s in summaries if "skipped" not in s]
    total_wall = sum(s["wall_s"] for s in measured) or 1.0
    lines = [begin_marker(label), f"### Measurements: {label}", ""]
    lines += [f"- {key}: {value}" for key, value in env.items()]
    lines += [
        "",
        "Medians of the repeats, each stage in a fresh process over the whole corpus. "
        "Peak memory is the rise of the process high-water mark during the stage (resident "
        "set, native allocations included). Share is of the summed wall time of the rows.",
        "",
        "| Stage | Plan row | Unit | Units | Wall (s) | CPU (s) | Units/s | Peak RSS added (MB) "
        "| Share |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for summary in summaries:
        spec = specs[summary["stage"]]
        if "skipped" in summary:
            lines.append(f"| {spec.label} | {spec.plan_row} | | | skipped: {summary['skipped']} |")
            continue
        lines.append(
            f"| {spec.label} | {spec.plan_row} | {summary['unit']} | {summary['units']} "
            f"| {_fmt(summary['wall_s'], 4)} | {_fmt(summary['cpu_s'], 4)} "
            f"| {_fmt(summary['units_per_s'], 1)} | {_fmt(summary['peak_rss_added_mb'], 1)} "
            f"| {summary['wall_s'] / total_wall:.1%} |"
        )
    lines += ["", "Ranking by wall time:", ""]
    ranked = sorted(measured, key=lambda s: s["wall_s"], reverse=True)
    lines += [
        f"{i}. {specs[s['stage']].label}: {_fmt(s['wall_s'], 3)} s ({s['wall_s'] / total_wall:.1%})"
        for i, s in enumerate(ranked, start=1)
    ]
    if loop_lag is not None:
        lines += [
            "",
            "Event-loop lag while OCR runs (heartbeat tick "
            f"{loop_lag['tick_s'] * 1000:.0f} ms; the longest gap between ticks):",
            "",
            "| OCR runs | Longest heartbeat gap (s) |",
            "|---|---|",
            f"| On the event loop (before R15-01) | {_fmt(loop_lag['inline_max_gap_s'], 3)} |",
            f"| In a worker thread (R15-01) | {_fmt(loop_lag['offloaded_max_gap_s'], 3)} |",
        ]
    lines += ["", end_marker(label), ""]
    return "\n".join(lines)


def splice(existing: str, label: str, block: str) -> str:
    """Replace the block of ``label`` in ``existing``, or append it when absent."""
    begin, end = begin_marker(label), end_marker(label)
    if begin in existing and end in existing:
        head, rest = existing.split(begin, 1)
        _, tail = rest.split(end, 1)
        return head + block.rstrip("\n") + tail
    return existing.rstrip("\n") + "\n\n" + block
