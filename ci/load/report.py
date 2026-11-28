#!/usr/bin/env python3
"""Merge Locust ``--csv`` stats and ``collect_metrics.py`` JSON into baseline tables.

Standard library only::

    python ci/load/report.py --scenario chat_ws \\
        --stats ci/load/results/chat_ws_stats.csv \\
        --metrics ci/load/results/chat_ws_metrics.json \\
        --update docs/roadmap/V0_3_0_LOAD_BASELINE.md

Without ``--update`` the table is printed. With it, the block between
``<!-- load-report:<scenario>:start -->`` and ``<!-- load-report:<scenario>:end -->`` in
the baseline document is replaced; nothing else in the file changes.

The 1.0.0 sign-off (R10-03) fills rows of ``docs/roadmap/V1_0_0_PERFORMANCE_SIGNOFF.md``
instead, one profile run or failure-injection log at a time::

    python ci/load/report.py signoff --run chat_streams --run-id <id> \\
        --stats ci/load/results/target_chat_streams_stats.csv \\
        --metrics ci/load/results/target_chat_streams_metrics.json \\
        --users 200 --update docs/roadmap/V1_0_0_PERFORMANCE_SIGNOFF.md
    python ci/load/report.py signoff --injection-log ci/load/results/soak_failures.json \\
        --run-id <id> --update docs/roadmap/V1_0_0_PERFORMANCE_SIGNOFF.md

Rows are found by the key in their first cell (for example ``(`chat_ttft_p95`)``); only the
Measured, Run id and Met? cells (or the soak and failure-injection result cells) change.
Values come from the files given; a value the files do not hold is written as ``n/a``.
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path
from typing import Any

NOT_MEASURED = "not yet measured"
TABLE_HEADER = (
    "| Request | Requests | p50 (ms) | p95 (ms) | Error rate "
    "| Queries/request p50 | Queries/request p95 | Max pool checked out |\n"
    "|---|---|---|---|---|---|---|---|"
)


def start_marker(scenario: str) -> str:
    return f"<!-- load-report:{scenario}:start -->"


def end_marker(scenario: str) -> str:
    return f"<!-- load-report:{scenario}:end -->"


def read_locust_stats(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def _number(value: str | None) -> float | None:
    if value is None or value.strip() in {"", "N/A"}:
        return None
    try:
        return float(value)
    except ValueError:
        return None


def _fmt(value: float | int | None, digits: int = 0) -> str:
    if value is None:
        return "n/a"
    return f"{value:.{digits}f}"


def display_name(row: dict[str, str]) -> str:
    kind = (row.get("Type") or "").strip()
    name = (row.get("Name") or "").strip()
    if not kind or name == "Aggregated":
        return "All requests"
    return name if name.startswith(f"{kind} ") else f"{kind} {name}"


def error_rate(row: dict[str, str]) -> float | None:
    requests = _number(row.get("Request Count"))
    failures = _number(row.get("Failure Count"))
    if not requests:
        return None
    return (failures or 0.0) / requests


def build_rows(stats: list[dict[str, str]], metrics: dict[str, Any]) -> list[str]:
    queries: dict[str, dict[str, Any]] = metrics.get("queries_per_request", {})
    pool_max = metrics.get("pool", {}).get("max_checked_out")
    rows: list[str] = []
    for row in sorted(stats, key=lambda r: (display_name(r) == "All requests", display_name(r))):
        name = display_name(row)
        is_total = name == "All requests"
        query_stats = queries.get(name)
        if query_stats is not None:
            q50, q95 = _fmt(query_stats.get("p50"), 1), _fmt(query_stats.get("p95"), 1)
        elif name.startswith(("WS ", "INGEST ")):
            q50 = q95 = "n/a (not HTTP)"
        else:
            q50 = q95 = "n/a"
        rate = error_rate(row)
        cells = [
            f"**{name}**" if is_total else f"`{name}`",
            _fmt(_number(row.get("Request Count"))),
            _fmt(_number(row.get("50%"))),
            _fmt(_number(row.get("95%"))),
            "n/a" if rate is None else f"{rate * 100:.2f}%",
            "" if is_total else q50,
            "" if is_total else q95,
            _fmt(pool_max) if is_total else "",
        ]
        rows.append("| " + " | ".join(cells) + " |")
    return rows


def render_table(stats: list[dict[str, str]], metrics: dict[str, Any]) -> str:
    rows = build_rows(stats, metrics)
    if not rows:
        rows = ["| " + " | ".join([NOT_MEASURED] * 8) + " |"]
    return TABLE_HEADER + "\n" + "\n".join(rows)


def replace_block(document: str, scenario: str, table: str) -> str:
    start, end = start_marker(scenario), end_marker(scenario)
    head, found_start, rest = document.partition(start)
    if not found_start:
        raise ValueError(f"marker {start} not found")
    _, found_end, tail = rest.partition(end)
    if not found_end:
        raise ValueError(f"marker {end} not found")
    return f"{head}{start}\n{table}\n{end}{tail}"


SIGNOFF_RUNS = ("chat_streams", "chat_queries", "non_llm_reads", "ingestion_50_page_pdf", "soak")
CHAT_ROUTE = "POST /api/v1/chat"


def _row(stats: list[dict[str, str]], name: str) -> dict[str, str] | None:
    return next((row for row in stats if display_name(row) == name), None)


def _p95(row: dict[str, str] | None) -> float | None:
    return None if row is None else _number(row.get("95%"))


def _seconds(value_ms: float | None, limit_s: float) -> dict[str, str]:
    if value_ms is None:
        return {"Measured": "n/a", "Met?": ""}
    seconds = value_ms / 1000
    return {"Measured": f"{seconds:.2f} s", "Met?": "yes" if seconds <= limit_s else "no"}


def _chat_streams(
    stats: list[dict[str, str]], pool: dict[str, Any], rate: str, users: int | None
) -> dict[str, dict[str, str]]:
    streams = (
        f"{users if users is not None else 'n/a'} users; error rate {rate}; "
        f"max pool checked out {_fmt(pool.get('max_checked_out'))} "
        f"(pool size {_fmt(pool.get('size'))})"
    )
    return {
        "chat_ttft_p95": _seconds(_p95(_row(stats, "WS time_to_first_event")), 2.5),
        "chat_full_answer_p95": _seconds(_p95(_row(stats, "WS full_answer")), 12.0),
        # Pool exhaustion needs the configured maximum: a reviewer decides Met?.
        "concurrent_streams": {"Measured": streams, "Met?": ""},
    }


def _chat_queries(metrics: dict[str, Any]) -> dict[str, dict[str, str]]:
    chat = metrics.get("queries_per_request", {}).get(CHAT_ROUTE)
    if chat is None or chat.get("p95") is None:
        return {"db_queries_per_chat": {"Measured": "n/a", "Met?": ""}}
    p95 = float(chat["p95"])
    measured = f"p95 {p95:.1f} (mean {_fmt(chat.get('mean'), 1)})"
    return {"db_queries_per_chat": {"Measured": measured, "Met?": "yes" if p95 <= 12 else "no"}}


def _soak(
    total: dict[str, str] | None, metrics: dict[str, Any], rate: str
) -> dict[str, dict[str, str]]:
    series = metrics.get("series", {})
    covered = series.get("covered_seconds")
    p95 = _p95(total)
    return {
        "soak_duration": {"Result": "n/a" if covered is None else f"{covered / 3600:.2f} h"},
        "soak_requests": {
            "Result": _fmt(None if total is None else _number(total.get("Request Count")))
        },
        "soak_error_rate": {"Result": rate},
        "soak_p95_all": {"Result": "n/a" if p95 is None else f"{p95:.0f} ms"},
        "soak_pool_max": {"Result": _fmt(metrics.get("pool", {}).get("max_checked_out"))},
        "soak_failed_scrapes": {"Result": _fmt(series.get("failed_scrapes"))},
    }


def signoff_values(
    run: str, stats: list[dict[str, str]], metrics: dict[str, Any], *, users: int | None = None
) -> dict[str, dict[str, str]]:
    """Row key -> cells to set, from one run's Locust stats and metrics summary."""
    total = _row(stats, "All requests")
    rate_value = None if total is None else error_rate(total)
    rate = "n/a" if rate_value is None else f"{rate_value * 100:.2f}%"
    if run == "chat_streams":
        return _chat_streams(stats, metrics.get("pool", {}), rate, users)
    if run == "chat_queries":
        return _chat_queries(metrics)
    if run == "non_llm_reads":
        p95 = _p95(total)
        if p95 is None:
            return {"non_llm_read_p95": {"Measured": "n/a", "Met?": ""}}
        met = "yes" if p95 <= 300 else "no"
        return {"non_llm_read_p95": {"Measured": f"{p95:.0f} ms", "Met?": met}}
    if run == "ingestion_50_page_pdf":
        p95 = _p95(_row(stats, "INGEST upload_to_indexed"))
        return {"ingestion_50_page_pdf_p95": _seconds(p95, 90.0)}
    if run == "soak":
        return _soak(total, metrics, rate)
    raise ValueError(f"unknown sign-off run {run!r}")


def injection_values(log: dict[str, Any]) -> dict[str, dict[str, str]]:
    """Row key -> cells from a ``failure_injection.py`` JSON log."""
    values: dict[str, dict[str, str]] = {}
    for action in log.get("actions", []):
        codes = action.get("returncodes") or []
        values[str(action["action"])] = {
            "Offset": f"+{float(action['offset_seconds']):g}s",
            "Status": str(action.get("status", "planned")),
            "Exit codes": ", ".join(str(code) for code in codes) or "none",
        }
    return values


def _cells(line: str) -> list[str]:
    return [cell.strip() for cell in line.strip().strip("|").split("|")]


def update_rows(document: str, values: dict[str, dict[str, str]], run_id: str) -> str:
    """Set named cells of rows whose first cell holds ``(`key`)``; other lines are kept."""
    lines = document.split("\n")
    header: list[str] = []
    found: set[str] = set()
    for index, line in enumerate(lines):
        if not line.startswith("|"):
            header = []
            continue
        cells = _cells(line)
        following = lines[index + 1] if index + 1 < len(lines) else ""
        if following.startswith("|---"):
            header = cells
            continue
        key = next((k for k in values if f"(`{k}`)" in cells[0]), None)
        if not header or key is None:
            continue
        for column, value in {**values[key], "Run id": run_id}.items():
            if column in header and header.index(column) < len(cells):
                cells[header.index(column)] = value.replace("|", "/")
        lines[index] = "| " + " | ".join(cells) + " |"
        found.add(key)
    missing = sorted(set(values) - found)
    if missing:
        raise ValueError(f"rows not found: {', '.join(missing)}")
    return "\n".join(lines)


def signoff_main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="Fill the 1.0.0 performance sign-off.")
    parser.add_argument("--run", choices=SIGNOFF_RUNS, help="profile run the files are from")
    parser.add_argument("--stats", help="Locust <prefix>_stats.csv")
    parser.add_argument("--metrics", help="collect_metrics.py JSON")
    parser.add_argument("--users", type=int, default=None, help="chat_streams: users per replica")
    parser.add_argument("--injection-log", help="failure_injection.py JSON log")
    parser.add_argument("--run-id", required=True, help="CI run, ticket, or results folder id")
    parser.add_argument("--update", help="sign-off markdown file to update in place")
    args = parser.parse_args(argv)
    if args.injection_log:
        log = json.loads(Path(args.injection_log).read_text(encoding="utf-8"))
        values = injection_values(log)
    elif args.run and args.stats:
        metrics: dict[str, Any] = {}
        if args.metrics:
            metrics = json.loads(Path(args.metrics).read_text(encoding="utf-8"))
        stats = read_locust_stats(Path(args.stats))
        values = signoff_values(args.run, stats, metrics, users=args.users)
    else:
        parser.error("give --run with --stats, or --injection-log")
    if not args.update:
        sys.stdout.write(json.dumps(values, indent=2, sort_keys=True) + "\n")
        return 0
    target = Path(args.update)
    try:
        updated = update_rows(target.read_text(encoding="utf-8"), values, args.run_id)
    except ValueError as exc:
        sys.stderr.write(f"error: {exc}\n")
        return 2
    target.write_text(updated, encoding="utf-8")
    return 0


def main(argv: list[str] | None = None) -> int:
    arguments = sys.argv[1:] if argv is None else list(argv)
    if arguments[:1] == ["signoff"]:
        return signoff_main(arguments[1:])
    parser = argparse.ArgumentParser(description="Render a load baseline table.")
    parser.add_argument("--scenario", required=True)
    parser.add_argument("--stats", required=True, help="Locust <prefix>_stats.csv")
    parser.add_argument("--metrics", help="collect_metrics.py JSON (optional)")
    parser.add_argument("--update", help="baseline markdown file to update in place")
    args = parser.parse_args(arguments)

    stats = read_locust_stats(Path(args.stats))
    metrics: dict[str, Any] = {}
    if args.metrics:
        metrics = json.loads(Path(args.metrics).read_text(encoding="utf-8"))
    table = render_table(stats, metrics)

    if not args.update:
        sys.stdout.write(table + "\n")
        return 0
    target = Path(args.update)
    try:
        updated = replace_block(target.read_text(encoding="utf-8"), args.scenario, table)
    except ValueError as exc:
        sys.stderr.write(f"error: {exc}\n")
        return 2
    target.write_text(updated, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
