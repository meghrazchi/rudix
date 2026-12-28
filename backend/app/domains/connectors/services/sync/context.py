"""State carried across the transactions of one sync run (R06-11).

Nothing here is an ORM object: every transaction loads the rows it writes, so a run can
span many sessions. The persisted checkpoint is ``connector_sync_runs.checkpoint_cursor``:
the provider cursor for the next page, or ``{"_rudix_phase": "finalize", "cursor_after":
...}`` once paging is done (a resumed full sync then only tombstones and completes). The
finalize checkpoint also keeps what was decided about deletions and how far the groups are.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Any
from uuid import UUID

from app.core.config import settings
from app.domains.connectors.schemas.access import ItemAccess
from app.domains.connectors.services.sync.common import SyncRunResult
from app.domains.connectors.services.sync.errors import is_temporary
from app.domains.connectors.services.sync.paging import PagingWatch
from app.models.connector_sync import ConnectorSyncRun

PHASE_KEY = "_rudix_phase"
PHASE_FINALIZE = "finalize"
_TASK = "connectors.sync.run"
_MIN_BUDGET_SECONDS = 60


class BudgetSpentError(Exception):
    """This task worked long enough: the run continues from its checkpoint in a new one."""


@dataclass
class LoopState:
    cursor: dict
    items_seen: int = 0
    items_upserted: int = 0
    items_deleted: int = 0
    pages_committed: int = 0
    paging_done: bool = False
    cursor_after: dict = field(default_factory=dict)
    resumed: bool = False
    items_skipped: int = 0
    watch: PagingWatch = field(default_factory=PagingWatch)
    # Decisions of the finalize phase that a resumed run must not take again.
    notes: dict[str, Any] = field(default_factory=dict)

    def counters(self) -> dict[str, int]:
        return {
            "items_skipped": self.items_skipped,
            "items_seen": self.items_seen,
            "items_upserted": self.items_upserted,
            "items_deleted": self.items_deleted,
        }

    @classmethod
    def from_run(cls, run: ConnectorSyncRun, *, start_cursor: dict) -> LoopState:
        """Continue from the run's checkpoint with its persisted counters, or start fresh."""
        checkpoint = run.checkpoint_cursor
        if checkpoint is None:
            return cls(cursor=dict(start_cursor))
        state = cls(
            cursor=dict(checkpoint),
            items_seen=run.items_seen or 0,
            items_upserted=run.items_upserted or 0,
            items_deleted=run.items_deleted or 0,
            pages_committed=run.pages_committed or 0,
            resumed=True,
            items_skipped=run.items_skipped or 0,
            watch=PagingWatch.load(run.paging_state),
        )
        if checkpoint.get(PHASE_KEY) == PHASE_FINALIZE:
            state.paging_done = True
            state.cursor_after = dict(checkpoint.get("cursor_after") or {})
            state.notes = dict(checkpoint.get("notes") or {})
        return state


def finalize_checkpoint(cursor_after: dict, notes: dict[str, Any] | None = None) -> dict:
    checkpoint = {PHASE_KEY: PHASE_FINALIZE, "cursor_after": dict(cursor_after)}
    return {**checkpoint, "notes": dict(notes)} if notes else checkpoint


def task_budget_seconds() -> float:
    """How long one task may take new pages: the setting, less when the soft time limit of the
    task leaves no room for the longest page after it."""
    limit = settings.celery_task_time_limits.get(_TASK)
    soft = limit.soft if limit else settings.celery_task_default_soft_time_limit
    longest_page = (
        2 * settings.connector_sync_call_timeout_seconds
        + settings.connector_sync_page_download_seconds
    )
    room = max(soft - longest_page, _MIN_BUDGET_SECONDS)
    return min(settings.connector_sync_run_budget_seconds, room)


@dataclass
class RunContext:
    run_id: UUID
    organization_id: UUID
    connection_id: UUID
    sync_job_id: UUID
    owner: str
    adapter: Any
    decrypted: dict
    provider_key: str | None
    provider_source_id: str | None
    external_source_id: UUID | None
    incremental: bool
    has_credential: bool
    state: LoopState
    # Set when the provider refused a download for now; the rest of the page waits.
    downloads_paused: bool = False
    # Monotonic times: when this task started, and when it last committed something.
    started: float = field(default_factory=time.monotonic)
    progressed: float = field(default_factory=time.monotonic)
    steps: int = 0
    # None: the caller holds the session and wants the whole run in one go.
    budget_seconds: float | None = None
    # Monotonic time after which the page leaves its downloads to the end of the run.
    downloads_until: float = 0.0
    download_error: Exception | None = None
    failed_downloads: int = 0
    # When the page that is stored now was asked for.
    page_asked_at: datetime | None = None
    # Items whose readers were fewer when the text was read than when they were listed.
    narrowed: dict[str, ItemAccess] = field(default_factory=dict)

    def finalize_values(self, notes: dict[str, Any]) -> dict[str, Any]:
        """The checkpoint of the finalize phase. A run that failed before its last page keeps
        the one of its pages: continued, it must not take the missing pages for deleted items."""
        if not self.state.paging_done:
            return {}
        return {"checkpoint_cursor": finalize_checkpoint(self.state.cursor_after, notes)}

    def advance(self) -> None:
        """Something was committed."""
        self.progressed = time.monotonic()
        self.steps += 1

    def check_budget(self) -> None:
        """Raise ``BudgetSpentError`` when the task's time is over; every task does one step."""
        if self.budget_seconds is None or self.steps == 0:
            return
        if time.monotonic() - self.started >= self.budget_seconds:
            raise BudgetSpentError

    def narrow(self, item: Any, found: ItemAccess) -> None:
        """Remember fewer readers for the rest of the run: a later page may still show the
        access that was read when the run began."""
        listed = item.access or ItemAccess.unknown()
        access = listed.narrowed_by(found)
        if access.digest() != listed.digest():
            self.narrowed[item.provider_item_id] = access

    def download_failed(self, exc: Exception) -> None:
        self.download_error = exc
        self.state = replace(self.state, items_skipped=self.state.items_skipped + 1)

    def count_download(self) -> None:
        """After each download: how many in a row failed because the source did not answer."""
        error, self.download_error = self.download_error, None
        self.failed_downloads = self.failed_downloads + 1 if error and is_temporary(error) else 0

    def result(
        self, status: str, *, error_message: str | None = None, requeue: int | None = None
    ) -> SyncRunResult:
        return SyncRunResult(
            sync_run_id=self.run_id,
            status=status,
            items_seen=self.state.items_seen,
            items_upserted=self.state.items_upserted,
            items_deleted=self.state.items_deleted,
            cursor_after={},
            error_message=error_message,
            requeue_after_seconds=requeue,
            pages_committed=self.state.pages_committed,
        )

    @property
    def mode(self) -> str:
        return "incremental" if self.incremental else "full"
