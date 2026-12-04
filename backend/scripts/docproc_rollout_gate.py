"""Rollout gate of one docproc stage engine, read from Prometheus (1.5.0, R15-08).

    python scripts/docproc_rollout_gate.py --prometheus-url http://prometheus:9090 \
        --stage ocr --target shadow --window 24h --engine ocr=shadow --engine pdf=shadow

Reads the counters the worker records (``rudix_docproc_shadow_total``,
``rudix_docproc_rust_total``, ``rudix_docproc_fallback_total``,
``rudix_docproc_permanent_total``, ``rudix_ingest_stage_seconds_count``) over the soak window
and the window before it, prints each gate of ``app.workers.ingestion.docproc_rollout``, and
exits 1 when any gate fails. Nothing is written and only counts are read; an optional bearer
token comes from ``PROMETHEUS_BEARER_TOKEN`` and is never printed.
"""

from __future__ import annotations

import argparse
import os
import re
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.workers.ingestion.docproc_rollout import (
    GateResult,
    GateThresholds,
    IngestWindow,
    StageWindow,
    Target,
    evaluate,
    passed,
)
from app.workers.ingestion.engines import EngineStage

_WINDOW = re.compile(r"^[1-9][0-9]{0,3}[smhdw]$")
_MATCHER = re.compile(
    r'^[A-Za-z_][A-Za-z0-9_]*="[^"\\\n{}]*"(,[A-Za-z_][A-Za-z0-9_]*="[^"\\\n{}]*")*$'
)
_ENGINES = ("python", "shadow", "rust")


class GateInputError(ValueError):
    """A flag value that cannot go into a PromQL query."""


def _selector(matchers: str, extra: str = "") -> str:
    parts = [p for p in (extra, matchers) if p]
    return "{" + ",".join(parts) + "}"


def _query(client: httpx.Client, base_url: str, expression: str) -> list[dict[str, Any]]:
    response = client.get(f"{base_url.rstrip('/')}/api/v1/query", params={"query": expression})
    response.raise_for_status()
    body = response.json()
    if body.get("status") != "success":
        raise RuntimeError("Prometheus answered an error status")
    result = body["data"]["result"]
    return result if isinstance(result, list) else []


def _total(series: list[dict[str, Any]]) -> float:
    return sum(float(item["value"][1]) for item in series)


def _by_label(series: list[dict[str, Any]], label: str) -> dict[str, float]:
    return {item["metric"].get(label, ""): float(item["value"][1]) for item in series}


def collect(
    client: httpx.Client,
    base_url: str,
    stage: EngineStage,
    window: str,
    matchers: str = "",
) -> tuple[StageWindow, IngestWindow, IngestWindow]:
    """The stage's counters over ``window`` plus the ingestion runs over it and before it."""
    if not _WINDOW.match(window):
        raise GateInputError("window must look like 24h, 7d, or 90m")
    if matchers and not _MATCHER.match(matchers):
        raise GateInputError('matchers must look like namespace="rudix",job="worker"')
    stage_sel = _selector(matchers, f'stage="{stage.value}"')

    def stage_sum(metric: str, by: str = "") -> list[dict[str, Any]]:
        group = f" by ({by})" if by else ""
        return _query(client, base_url, f"sum{group} (increase({metric}{stage_sel}[{window}]))")

    ingest_sel = _selector(matchers, 'outcome=~"completed|failed"')

    def ingest(offset: str) -> IngestWindow:
        expression = (
            f"sum by (outcome) (increase(rudix_ingest_stage_seconds_count{ingest_sel}"
            f"[{window}]{offset}))"
        )
        counts = _by_label(_query(client, base_url, expression), "outcome")
        return IngestWindow(completed=counts.get("completed", 0), failed=counts.get("failed", 0))

    stage_window = StageWindow.from_outcomes(
        shadow=_by_label(stage_sum("rudix_docproc_shadow_total", "outcome"), "outcome"),
        rust_served=_total(stage_sum("rudix_docproc_rust_total")),
        fallbacks=_total(stage_sum("rudix_docproc_fallback_total")),
        permanent=_total(stage_sum("rudix_docproc_permanent_total")),
    )
    return stage_window, ingest(""), ingest(f" offset {window}")


def render(stage: EngineStage, target: Target, results: list[GateResult]) -> str:
    lines = [f"docproc rollout gate: stage {stage.value}, soak on {target.value}"]
    lines += [f"  [{'pass' if r.passed else 'FAIL'}] {r.name}: {r.detail}" for r in results]
    lines.append("result: " + ("all gates pass" if passed(results) else "at least one gate failed"))
    return "\n".join(lines)


def _parse_engines(values: Sequence[str]) -> dict[EngineStage, str]:
    engines: dict[EngineStage, str] = {}
    for value in values:
        name, _, engine = value.partition("=")
        if name not in EngineStage.__members__ or engine not in _ENGINES:
            raise GateInputError(f"--engine must look like ocr=rust (got {value!r})")
        engines[EngineStage(name)] = engine
    return engines


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--prometheus-url", required=True)
    parser.add_argument("--stage", required=True, choices=[s.value for s in EngineStage])
    parser.add_argument("--target", required=True, choices=[t.value for t in Target])
    parser.add_argument("--window", default="24h")
    parser.add_argument("--matchers", default="", help='for example namespace="rudix-staging"')
    parser.add_argument("--engine", action="append", default=[], help="stage=engine, repeatable")
    parser.add_argument("--min-samples", type=int, default=GateThresholds.min_samples)
    parser.add_argument("--max-mismatch-rate", type=float, default=None)
    parser.add_argument("--max-fallback-rate", type=float, default=GateThresholds.max_fallback_rate)
    parser.add_argument(
        "--max-failure-increase", type=float, default=GateThresholds.max_failure_increase
    )
    return parser


def main(argv: Sequence[str] | None = None, client: httpx.Client | None = None) -> int:
    args = _parser().parse_args(argv)
    stage, target = EngineStage(args.stage), Target(args.target)
    token = os.environ.get("PROMETHEUS_BEARER_TOKEN")
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    owned = client is None
    http = client or httpx.Client(timeout=30.0, headers=headers)
    try:
        engines = _parse_engines(args.engine)
        stage_window, current, previous = collect(
            http, args.prometheus_url, stage, args.window, args.matchers
        )
    except (GateInputError, httpx.HTTPError, RuntimeError, KeyError, ValueError) as exc:
        # The message names the problem, never the URL, the token, or a response body.
        print(f"docproc rollout gate: cannot evaluate ({type(exc).__name__})", file=sys.stderr)
        return 2
    finally:
        if owned:
            http.close()
    thresholds = GateThresholds(
        min_samples=args.min_samples,
        max_mismatch_rate=args.max_mismatch_rate,
        max_fallback_rate=args.max_fallback_rate,
        max_failure_increase=args.max_failure_increase,
    )
    results = evaluate(
        stage,
        target,
        engines=engines,
        window=stage_window,
        current=current,
        previous=previous,
        thresholds=thresholds,
    )
    print(render(stage, target, results))
    return 0 if passed(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
