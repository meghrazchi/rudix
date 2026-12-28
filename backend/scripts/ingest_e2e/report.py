"""Markdown tables of the end-to-end ingestion benchmark."""

from __future__ import annotations

from typing import Any

_COLUMNS = (
    ("Mean latency (s)", "latency_mean_s", "{:.2f}"),
    ("Max latency (s)", "latency_max_s", "{:.2f}"),
    ("First indexed (s)", "first_indexed_s", "{:.2f}"),
    ("Makespan (s)", "makespan_s", "{:.2f}"),
    ("Handoff gap (s)", "handoff_gap_mean_s", "{:.3f}"),
    ("SQL statements", "statements", "{:d}"),
    ("Peak tree RSS (MB)", "peak_tree_mb", "{:.0f}"),
)


def _row(cells: list[str]) -> str:
    return "| " + " | ".join(cells) + " |"


def render_table(payloads: list[dict[str, Any]]) -> str:
    """Summary per workload and label, then wall time per stage."""
    names = list(dict.fromkeys(name for p in payloads for name in p["workloads"]))
    lines = [
        _row(["Workload", "Run", *(title for title, _, _ in _COLUMNS)]),
        _row(["---"] * (len(_COLUMNS) + 2)),
    ]
    for name in names:
        for payload in payloads:
            result = payload["workloads"].get(name)
            if result is not None:
                cells = [fmt.format(result[key]) for _, key, fmt in _COLUMNS]
                lines.append(_row([name, payload["label"], *cells]))
    lines += ["", *_stage_table(names, payloads)]
    return "\n".join(lines)


def _stage_table(names: list[str], payloads: list[dict[str, Any]]) -> list[str]:
    stages = ["extract", "clean_detect", "dlp", "chunk", "embed", "index", "finalize"]
    lines = [
        _row(["Workload", "Run", *(f"{s} (s)" for s in stages), "Longest loop gap (s)"]),
        _row(["---"] * (len(stages) + 3)),
    ]
    for name in names:
        for payload in payloads:
            result = payload["workloads"].get(name)
            if result is None:
                continue
            rows = result["stages"]
            cells = [f"{rows[s]['wall_s']:.3f}" if s in rows else "-" for s in stages]
            gap = max(row["max_gap_s"] for row in rows.values())
            lines.append(_row([name, payload["label"], *cells, f"{gap:.3f}"]))
    return lines
