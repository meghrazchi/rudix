"""Admin contracts of the document relation graph: status and backfill (R14-08)."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict


class _Model(BaseModel):
    model_config = ConfigDict(frozen=True)


class RelationSyncCounts(_Model):
    """Indexed documents by the outcome of their last relation sync."""

    completed: int = 0
    partial: int = 0
    failed: int = 0
    skipped: int = 0
    not_synced: int = 0


class RelationStatusResponse(_Model):
    graph_status: Literal["ok", "unavailable"]
    relations_by_type: dict[str, int]
    relations_total: int
    last_relation_change_at: str | None
    documents: RelationSyncCounts
    failures: int


class BackfillStartedResponse(_Model):
    job_id: str
    status: Literal["queued"] = "queued"
