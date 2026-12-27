"""Request/response Pydantic schemas for the connector sync API."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class CreateSyncJobRequest(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    external_source_id: str | None = None
    collection_id: str | None = None
    schedule: dict[str, Any] = Field(
        default_factory=lambda: {"type": "interval", "interval_minutes": 60}
    )


class SyncScheduleResponse(BaseModel):
    type: str
    interval_minutes: int | None = None


class SyncJobResponse(BaseModel):
    id: str
    organization_id: str
    connection_id: str
    external_source_id: str | None
    collection_id: str | None
    name: str
    status: str
    schedule: dict[str, Any]
    last_run_at: str | None
    error_message: str | None
    created_at: str
    updated_at: str


class SyncRunProgress(BaseModel):
    """What the run is doing now. ``state``: queued, waiting_for_other_syncs, syncing,
    waiting_for_source, retrying, confirming, interrupted, completed, failed, cancelled."""

    state: str
    message: str
    items_seen: int
    # Items left out or not readable; files among them are tried again by the next syncs.
    items_skipped: int = 0
    # Items missing from a full pass that stay until a second one confirms it.
    deletions_held: int = 0
    last_progress_at: str | None = None
    resume_at: str | None = None
    attempt: int | None = None
    max_attempts: int | None = None
    reason_code: str | None = None
    next_step: str | None = None


class SyncRunResponse(BaseModel):
    id: str
    organization_id: str
    sync_job_id: str
    connection_id: str
    external_source_id: str | None
    status: str
    trigger_type: str
    sync_version: int
    started_at: str | None
    completed_at: str | None
    items_seen: int
    items_upserted: int
    items_deleted: int
    cursor_before: dict[str, Any]
    cursor_after: dict[str, Any]
    error_message: str | None
    error_details: dict[str, Any]
    created_at: str
    updated_at: str
    # 0.6.0 (R06-11): when the last page committed with its checkpoint, and how many pages
    # have committed. A cancelled or interrupted run keeps both.
    checkpoint_at: str | None = None
    pages_committed: int = 0
    progress: SyncRunProgress | None = None


class TriggerSyncNowResponse(BaseModel):
    sync_run_id: str
    status: str
    message: str


class SyncRunsListResponse(BaseModel):
    items: list[SyncRunResponse]
    total: int


class SyncJobsListResponse(BaseModel):
    items: list[SyncJobResponse]
    total: int


class UpdateSyncJobStatusRequest(BaseModel):
    status: str = Field(pattern="^(active|paused|disabled)$")


class SyncConflictResponse(BaseModel):
    id: str
    organization_id: str
    connection_id: str
    external_item_id: str | None
    sync_run_id: str | None
    provider_item_id: str
    conflict_type: str
    status: str
    conflict_detail: dict[str, Any]
    resolved_by_user_id: str | None
    resolved_at: str | None
    resolution_strategy: str | None
    created_at: str
    updated_at: str


class SyncConflictsListResponse(BaseModel):
    items: list[SyncConflictResponse]
    total: int


class ResolveConflictRequest(BaseModel):
    resolution: str = Field(pattern="^(resolved|dismissed)$")
    resolution_strategy: str | None = Field(
        default=None,
        max_length=64,
        pattern="^(keep_local|overwrite_remote|merge|acknowledge|none)?$",
    )


class ForceFullResyncResponse(BaseModel):
    sync_run_id: str
    status: str
    message: str
