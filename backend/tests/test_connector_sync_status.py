"""One plain sentence for every state a sync run can be in."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from prometheus_client import generate_latest

from app.core.config import settings
from app.core.metrics import registry
from app.core.metrics_workers import (
    record_connector_sync_stopped,
    set_connector_sync_stalled,
)
from app.domains.connectors.services.sync.status import describe_run
from app.models.connector_sync import ConnectorSyncRun

NOW = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
LATER = NOW + timedelta(minutes=30)


def run(status: str, **values: Any) -> ConnectorSyncRun:
    row = ConnectorSyncRun(status=status, items_seen=120)
    for name, value in values.items():
        setattr(row, name, value)
    return row


@pytest.mark.parametrize(
    ("row", "state", "sentence"),
    [
        (run("queued"), "queued", "Waiting for a free worker."),
        (run("running"), "queued", "Waiting for a free worker."),
        (
            run("queued", waiting_reason="cap"),
            "waiting_for_other_syncs",
            "Waiting until another sync has finished.",
        ),
        (
            run("running", waiting_reason="rate_limit", resume_at=LATER),
            "waiting_for_source",
            "The source asked to wait. Continues at 12:30 UTC.",
        ),
        (
            run(
                "running",
                waiting_reason="error",
                # SQLite returns times without a zone.
                resume_at=LATER.replace(tzinfo=None),
                retry_count=2,
                error_message="The source did not answer.",
            ),
            "retrying",
            "The source did not answer. Trying again at 12:30 UTC (attempt 2 of 6).",
        ),
        (
            run("queued", waiting_reason="confirm", resume_at=LATER),
            "confirming",
            "Checking at 12:30 UTC whether missing items are really gone.",
        ),
        (
            run("running", waiting_reason="error", resume_at=NOW - timedelta(minutes=1)),
            "queued",
            "Waiting for a free worker.",
        ),
        (
            run("running", lease_owner="w", heartbeat_at=NOW),
            "syncing",
            "Syncing, 120 items so far.",
        ),
        (
            run("running", lease_owner="w", heartbeat_at=NOW - timedelta(hours=1)),
            "interrupted",
            "The sync was interrupted. It continues by itself.",
        ),
        (run("running", lease_owner="w"), "interrupted", None),
        (run("completed"), "completed", "Finished, 120 items."),
        (run("cancelled"), "cancelled", "Stopped by a person."),
        (
            run(
                "failed",
                error_message="The source refused the sign-in.",
                error_details_json={"code": "auth_error"},
            ),
            "failed",
            "Stopped: The source refused the sign-in. Sign in to the source again.",
        ),
        (
            run("failed"),
            "failed",
            "Stopped: unknown error The next scheduled sync tries again, or sync now.",
        ),
    ],
)
def test_every_state_is_said_in_one_sentence(
    row: ConnectorSyncRun, state: str, sentence: str | None
) -> None:
    progress = describe_run(row, NOW)
    assert progress.state == state
    if sentence is not None:
        assert progress.message == sentence


def test_progress_carries_counts_and_times() -> None:
    row = run(
        "running",
        lease_owner="w",
        heartbeat_at=datetime.now(UTC),
        last_progress_at=NOW,
        items_skipped=3,
        deletions_held=4,
    )
    progress = describe_run(row)
    assert (progress.state, progress.items_seen) == ("syncing", 120)
    assert (progress.items_skipped, progress.deletions_held) == (3, 4)
    assert progress.last_progress_at == NOW.isoformat()
    assert progress.resume_at is None and progress.attempt is None


def test_stopped_and_stalled_runs_are_measured(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "metrics_enabled", False)
    set_connector_sync_stalled("queued", 9)
    monkeypatch.setattr(settings, "metrics_enabled", True)
    record_connector_sync_stopped("paging_loop")
    set_connector_sync_stalled("queued", 2)
    exported = generate_latest(registry).decode()
    assert 'rudix_connector_sync_stopped_total{code="paging_loop"}' in exported
    assert 'rudix_connector_sync_stalled_runs{state="queued"} 2.0' in exported
