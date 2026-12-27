"""What a run is doing, in one word for the UI and one plain sentence for API callers."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from app.core.config import settings
from app.domains.connectors.schemas.sync import SyncRunProgress
from app.models.connector_sync import ConnectorSyncRun
from app.models.enums import ConnectorSyncRunStatus

_QUEUED = ConnectorSyncRunStatus.queued.value
_RUNNING = ConnectorSyncRunStatus.running.value
_WAITING = {"rate_limit": "waiting_for_source", "error": "retrying", "confirm": "confirming"}
_NEXT_STEP = {
    "auth_error": "Sign in to the source again.",
    "connection_not_active": "Sign in to the source again.",
    "permission_denied": "Give the account access to the source, then sync again.",
    "setup_incomplete": "Choose what to sync.",
    "paging_loop": "Run a full resync. If it happens again, tell support.",
    "listing_incomplete": "Run a full resync. If it happens again, tell support.",
    "too_many_bad_items": "Run a full resync. If it happens again, tell support.",
    "worker_lost": "Sync again. If it happens again, tell support.",
}
_RETRY_LATER = "The next scheduled sync tries again, or sync now."


def _utc(value: datetime | None) -> datetime | None:
    return value.replace(tzinfo=UTC) if value is not None and value.tzinfo is None else value


def _state(run: ConnectorSyncRun, now: datetime) -> str:
    if run.status not in (_QUEUED, _RUNNING):
        return run.status
    resume_at = _utc(run.resume_at)
    if resume_at is not None and resume_at > now and run.waiting_reason in _WAITING:
        return _WAITING[run.waiting_reason]
    if run.waiting_reason == "cap":
        return "waiting_for_other_syncs"
    if run.status == _QUEUED or run.lease_owner is None:
        return "queued"
    beat = _utc(run.heartbeat_at)
    stale = now - timedelta(seconds=settings.connector_sync_stale_seconds)
    return "interrupted" if beat is None or beat < stale else "syncing"


def _sentence(progress: SyncRunProgress, run: ConnectorSyncRun, resume_at: datetime | None) -> str:
    at = f"{resume_at:%H:%M} UTC" if resume_at else "soon"
    sentences = {
        "queued": "Waiting for a free worker.",
        "waiting_for_other_syncs": "Waiting until another sync has finished.",
        "waiting_for_source": f"The source asked to wait. Continues at {at}.",
        "retrying": (
            f"{run.error_message or 'An error stopped the sync for now.'} "
            f"Trying again at {at} (attempt {progress.attempt} of {progress.max_attempts})."
        ),
        "confirming": f"Checking at {at} whether missing items are really gone.",
        "syncing": f"Syncing, {run.items_seen} items so far.",
        "interrupted": "The sync was interrupted. It continues by itself.",
        "completed": f"Finished, {run.items_seen} items.",
        "cancelled": "Stopped by a person.",
        "failed": f"Stopped: {run.error_message or 'unknown error'} {progress.next_step or ''}",
    }
    return sentences[progress.state].strip()


def describe_run(run: ConnectorSyncRun, now: datetime | None = None) -> SyncRunProgress:
    moment = now or datetime.now(UTC)
    state = _state(run, moment)
    resume_at = _utc(run.resume_at) if state in _WAITING.values() else None
    code = (run.error_details_json or {}).get("code") if state in ("retrying", "failed") else None
    last = _utc(run.last_progress_at or run.checkpoint_at or run.started_at)
    progress = SyncRunProgress(
        state=state,
        message="",
        items_seen=run.items_seen,
        items_skipped=run.items_skipped or 0,
        deletions_held=run.deletions_held or 0,
        last_progress_at=last.isoformat() if last else None,
        resume_at=resume_at.isoformat() if resume_at else None,
        attempt=(run.retry_count or 0) if state == "retrying" else None,
        max_attempts=settings.connector_sync_max_retries if state == "retrying" else None,
        reason_code=code,
        next_step=_NEXT_STEP.get(str(code), _RETRY_LATER) if state == "failed" else None,
    )
    progress.message = _sentence(progress, run, resume_at)
    return progress
