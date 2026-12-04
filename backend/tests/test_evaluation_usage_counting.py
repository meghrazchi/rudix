"""Evaluation runs are counted per run, not per question (R12-11)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from uuid import uuid4

from app.domains.evaluations.services.evaluation_usage import (
    EVALUATION_CHAT_COMPLETION_EVENT,
    count_evaluation_runs,
    evaluation_run_key,
)
from app.interfaces.http import admin
from app.models.usage import UsageEvent


def test_evaluation_run_key_groups_chat_pipeline_events_by_run() -> None:
    run = {"evaluation_run_id": "r1"}
    assert evaluation_run_key("chat.completion", run, "a") is None
    assert evaluation_run_key(None, run, "a") is None
    assert evaluation_run_key(EVALUATION_CHAT_COMPLETION_EVENT, run, "a") == "run:r1"
    # Missing or invalid run id, non-dict metadata, or another evaluation event: per event.
    assert evaluation_run_key(EVALUATION_CHAT_COMPLETION_EVENT, {}, "a") == "event:a"
    assert evaluation_run_key(EVALUATION_CHAT_COMPLETION_EVENT, {"evaluation_run_id": 3}, "b") == (
        "event:b"
    )
    assert evaluation_run_key(EVALUATION_CHAT_COMPLETION_EVENT, None, "c") == "event:c"
    assert evaluation_run_key("evaluation.run", run, "d") == "event:d"


def test_count_evaluation_runs_counts_distinct_runs() -> None:
    events = [
        (EVALUATION_CHAT_COMPLETION_EVENT, {"evaluation_run_id": "r1"}, "1"),
        (EVALUATION_CHAT_COMPLETION_EVENT, {"evaluation_run_id": "r1"}, "2"),
        (EVALUATION_CHAT_COMPLETION_EVENT, {"evaluation_run_id": "r1"}, "3"),
        (EVALUATION_CHAT_COMPLETION_EVENT, {"evaluation_run_id": "r2"}, "4"),
        ("evaluation.run", {}, "5"),
        ("chat.completion", {}, "6"),
    ]
    assert count_evaluation_runs(events) == 3
    assert count_evaluation_runs([]) == 0


def _usage_event(event_type: str, metadata: dict) -> UsageEvent:
    return UsageEvent(
        organization_id=uuid4(),
        event_type=event_type,
        input_tokens=10,
        output_tokens=5,
        cost_usd=Decimal("0.01"),
        metadata_json=metadata,
    )


def test_dashboard_bucket_counts_one_run_for_many_questions() -> None:
    bucket = admin._DashboardBucketAccumulator(date(2026, 1, 1), date(2026, 1, 1))
    run = {"evaluation_run_id": str(uuid4())}
    for _ in range(3):
        bucket.add_event(_usage_event(EVALUATION_CHAT_COMPLETION_EVENT, run))
    assert bucket.evaluation_runs == 1
    # Tokens and cost of every question stay in the totals.
    assert bucket.input_tokens == 30 and bucket.estimated_cost_usd == Decimal("0.03")
    # A bare "evaluation" event type (no dot) still counts as its own run.
    # Keep references: the fallback key is the object identity of a live event.
    others = [_usage_event("evaluation", {}), _usage_event("evaluation.run", {})]
    for event in others:
        bucket.add_event(event)
    assert bucket.evaluation_runs == 3
