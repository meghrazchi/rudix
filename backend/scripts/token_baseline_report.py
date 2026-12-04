"""Token and cost baseline per chat stage (1.2.0, R12-01).

Reads the chat runs (``usage_events`` of type ``chat.completion``) one organization wrote
in a window, takes each run's ``metadata.stage_costs`` (written by the token ledger) and
writes ``docs/roadmap/V1_2_0_TOKEN_BASELINE.md``: per stage the tokens and cost per run
(p50, p95), calls per question, and the cache hit rate; per question the totals; and the
accuracy metrics of the evaluation run the questions belong to. Later 1.2.0 packages report
their delta against this file.

Workflow (inside the API container, against a staging or local stack):

    # 1. Ask the evaluation set's questions through the real chat pipeline (optional; skip
    #    when the window already holds the runs). The questions file is the accuracy set
    #    JSON (``{"questions": [{"question": "..."}]}``); the token needs the chat scope.
    RUDIX_API_BASE_URL=http://localhost:8000/api/v1 RUDIX_API_TOKEN=... \\
      python scripts/token_baseline_report.py --organization-id <uuid> \\
        --questions tests/fixtures/accuracy_smoke/questions.json \\
        --accuracy-report artifacts/accuracy-eval-report.json \\
        --label "gpt-5-mini, rerank on" --output ../docs/roadmap/V1_2_0_TOKEN_BASELINE.md

The accuracy report is the JSON ``ci/scripts/accuracy_eval_runner.py`` writes. Without it the
accuracy section says so; numbers are never invented. The report holds counts, labels, and
amounts only: no prompt, answer, or document text. It reads on the maintenance session and
filters by the organization id explicitly.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import os
import sys
import urllib.request
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID

from sqlalchemy import select

from app.db.session import maintenance_session
from app.models.usage import UsageEvent

COMPLETED_EVENT = "chat.completion"
DEFAULT_OUTPUT = Path(__file__).resolve().parents[2] / "docs/roadmap/V1_2_0_TOKEN_BASELINE.md"
DEFAULT_WINDOW_DAYS = 1
Poster = Callable[[str, str, dict[str, Any]], None]


def percentile(values: Sequence[float], fraction: float) -> float:
    """Nearest-rank percentile; 0.0 for no values."""
    if not values:
        return 0.0
    ordered = sorted(values)
    rank = max(1, math.ceil(fraction * len(ordered)))
    return float(ordered[min(rank, len(ordered)) - 1])


def _number(value: object) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return 0.0
    return float(value) if value > 0 else 0.0


@dataclass
class StageStats:
    tokens: list[float] = field(default_factory=list)
    costs: list[float] = field(default_factory=list)
    calls: list[float] = field(default_factory=list)
    prompt_tokens: float = 0.0
    cached_tokens: float = 0.0

    @property
    def cache_hit_rate(self) -> float:
        return self.cached_tokens / self.prompt_tokens if self.prompt_tokens else 0.0


@dataclass
class Baseline:
    questions: int = 0
    unrecorded: int = 0
    stages: dict[str, StageStats] = field(default_factory=dict)
    question_tokens: list[float] = field(default_factory=list)
    question_costs: list[float] = field(default_factory=list)
    question_calls: list[float] = field(default_factory=list)


def aggregate(metadatas: Sequence[Mapping[str, Any]]) -> Baseline:
    """Fold the ``metadata_json`` of completed chat runs into per-stage statistics."""
    baseline = Baseline()
    for metadata in metadatas:
        baseline.questions += 1
        stage_costs = metadata.get("stage_costs")
        if not isinstance(stage_costs, Mapping) or not stage_costs:
            baseline.unrecorded += 1
            continue
        tokens = cost = calls = 0.0
        for stage, entry in stage_costs.items():
            if not isinstance(entry, Mapping):
                continue
            stats = baseline.stages.setdefault(str(stage), StageStats())
            prompt = _number(entry.get("prompt_tokens"))
            stage_tokens = prompt + _number(entry.get("completion_tokens"))
            stage_calls = _number(entry["calls"]) if "calls" in entry else 1.0
            stats.tokens.append(stage_tokens)
            stats.costs.append(_number(entry.get("cost_usd")))
            stats.calls.append(stage_calls)
            stats.prompt_tokens += prompt
            stats.cached_tokens += _number(entry.get("cached_tokens"))
            tokens += stage_tokens
            cost += _number(entry.get("cost_usd"))
            calls += stage_calls
        baseline.question_tokens.append(tokens)
        baseline.question_costs.append(cost)
        baseline.question_calls.append(calls)
    return baseline


def accuracy_metrics(report: Mapping[str, Any] | None) -> dict[str, float]:
    """Numeric entries of the accuracy report's ``evaluation_summary``."""
    summary = report.get("evaluation_summary") if report else None
    if not isinstance(summary, Mapping):
        return {}
    return {
        str(name): float(value)
        for name, value in sorted(summary.items())
        if isinstance(value, int | float) and not isinstance(value, bool)
    }


def render(
    baseline: Baseline,
    *,
    label: str,
    window: tuple[date, date],
    accuracy: Mapping[str, float],
    generated_at: datetime,
) -> str:
    lines = [
        "# 1.2.0 token baseline",
        "",
        f"Label: {label}. Window: {window[0]} to {window[1]}. "
        f"Generated {generated_at:%Y-%m-%d %H:%M} UTC by `backend/scripts/token_baseline_report.py`.",
        "",
        f"Completed questions: {baseline.questions}"
        f" (without a stage breakdown: {baseline.unrecorded}).",
        "",
        "## Per question",
        "",
        "| Metric | p50 | p95 |",
        "|---|---|---|",
        f"| Tokens | {percentile(baseline.question_tokens, 0.5):.0f} "
        f"| {percentile(baseline.question_tokens, 0.95):.0f} |",
        f"| Cost (USD) | {percentile(baseline.question_costs, 0.5):.6f} "
        f"| {percentile(baseline.question_costs, 0.95):.6f} |",
        f"| Provider calls | {percentile(baseline.question_calls, 0.5):.0f} "
        f"| {percentile(baseline.question_calls, 0.95):.0f} |",
        "",
        "## Per stage",
        "",
        "Tokens and cost are per run that used the stage; calls are per run; the cache hit "
        "rate is cached prompt tokens over prompt tokens.",
        "",
        "| Stage | Runs | Tokens p50 | Tokens p95 | Cost p50 | Cost p95 | Calls p50 "
        "| Calls p95 | Cache hit |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for stage, stats in sorted(baseline.stages.items()):
        lines.append(
            f"| {stage} | {len(stats.tokens)} "
            f"| {percentile(stats.tokens, 0.5):.0f} | {percentile(stats.tokens, 0.95):.0f} "
            f"| {percentile(stats.costs, 0.5):.6f} | {percentile(stats.costs, 0.95):.6f} "
            f"| {percentile(stats.calls, 0.5):.0f} | {percentile(stats.calls, 0.95):.0f} "
            f"| {stats.cache_hit_rate:.1%} |"
        )
    lines += ["", "## Accuracy", ""]
    if accuracy:
        lines += ["| Metric | Value |", "|---|---|"]
        lines += [f"| {name} | {value:.4g} |" for name, value in accuracy.items()]
    else:
        lines.append("No accuracy report was given; run `ci/scripts/accuracy_eval_runner.py`.")
    return "\n".join(lines) + "\n"


def _resolve_window(from_date: date | None, to_date: date | None, today: date) -> tuple[date, date]:
    end = to_date or today
    start = from_date or end - timedelta(days=DEFAULT_WINDOW_DAYS - 1)
    if start > end:
        raise ValueError("--from must not be after --to")
    return start, end


async def collect(
    session: Any, organization_id: UUID, window: tuple[date, date]
) -> list[Mapping[str, Any]]:
    start = datetime.combine(window[0], time.min, tzinfo=UTC)
    end = datetime.combine(window[1] + timedelta(days=1), time.min, tzinfo=UTC)
    rows = await session.execute(
        select(UsageEvent.metadata_json).where(
            UsageEvent.organization_id == organization_id,
            UsageEvent.event_type == COMPLETED_EVENT,
            UsageEvent.created_at >= start,
            UsageEvent.created_at < end,
        )
    )
    return [m if isinstance(m, Mapping) else {} for (m,) in rows.all()]


def _http_post(url: str, token: str, body: dict[str, Any]) -> None:
    request = urllib.request.Request(
        url,
        data=json.dumps(body).encode(),
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "User-Agent": "rudix-token-baseline/1.0",
        },
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=120) as response:
        response.read()


def drive_questions(path: Path, api_base: str, token: str, post: Poster = _http_post) -> int:
    """Ask every question of the set once through ``POST /chat``; returns the count."""
    document = json.loads(path.read_text("utf-8"))
    questions = [
        item["question"]
        for item in document.get("questions", [])
        if isinstance(item, Mapping) and isinstance(item.get("question"), str)
    ]
    for question in questions:
        post(f"{api_base.rstrip('/')}/chat", token, {"question": question})
    return len(questions)


def _parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--organization-id", type=UUID, required=True)
    parser.add_argument("--from", dest="from_date", type=date.fromisoformat)
    parser.add_argument("--to", dest="to_date", type=date.fromisoformat)
    parser.add_argument("--label", default="baseline")
    parser.add_argument("--questions", type=Path, help="ask these questions before reporting")
    parser.add_argument("--accuracy-report", type=Path)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    return parser.parse_args(argv)


async def run(
    argv: Sequence[str] | None = None,
    *,
    session_factory: Any = maintenance_session,
    post: Poster = _http_post,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> int:
    args = _parse_args(argv)
    if args.questions is not None:
        api_base = os.environ.get("RUDIX_API_BASE_URL", "").strip()
        token = os.environ.get("RUDIX_API_TOKEN", "").strip()
        if not api_base or not token:
            print("RUDIX_API_BASE_URL and RUDIX_API_TOKEN are required with --questions")
            return 2
        asked = await asyncio.to_thread(drive_questions, args.questions, api_base, token, post)
        print(f"asked={asked}")
    generated_at = now()
    try:
        window = _resolve_window(args.from_date, args.to_date, generated_at.date())
    except ValueError as exc:
        print(str(exc))
        return 2
    async with session_factory() as session:
        metadatas = await collect(session, args.organization_id, window)
    report = json.loads(args.accuracy_report.read_text("utf-8")) if args.accuracy_report else None
    text = render(
        aggregate(metadatas),
        label=args.label,
        window=window,
        accuracy=accuracy_metrics(report),
        generated_at=generated_at,
    )
    args.output.write_text(text, "utf-8")
    print(f"questions={len(metadatas)} output={args.output}")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    return asyncio.run(run(argv))


if __name__ == "__main__":
    sys.exit(main())
