"""Progress, checkpoint, and cancellation of one export job (R17-04).

``Progress`` is the in-memory counter the export updates; ``JobProgressSink`` persists it on
``workspace_portability_jobs`` (stage, ``progress``, ``checkpoint``) in its own short
transaction and reports whether cancellation was requested. The export is not resumable: the
checkpoint only records how far a failed or cancelled run got.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol

from app.core.metrics_portability import StageTimer, record_volume


class ExportCancelled(Exception):
    """``cancel_requested_at`` was set; the run stops between batches."""


class ProgressSink(Protocol):
    async def publish(self, stage: str, progress: dict[str, Any]) -> None:
        """Persist the stage and progress counters."""

    async def cancel_requested(self) -> bool:
        """Whether ``cancel_requested_at`` is set on the job."""


@dataclass(slots=True)
class Progress:
    stage: str = "queued"
    tables_total: int = 0
    tables_done: int = 0
    rows: int = 0
    objects: int = 0
    bytes: int = 0
    current: str | None = None
    extra: dict[str, Any] = field(default_factory=dict)

    def as_json(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "tables_total": self.tables_total,
            "tables_done": self.tables_done,
            "rows": self.rows,
            "objects": self.objects,
            "bytes": self.bytes,
            "current": self.current,
        }
        out.update(self.extra)
        return out


class ProgressTracker:
    """Counts work; checks for cancellation after every batch and flushes every N batches."""

    def __init__(self, sink: ProgressSink, *, flush_every: int = 5) -> None:
        self.state = Progress()
        self._sink = sink
        self._every = max(1, flush_every)
        self._pending = 0
        self._timer = StageTimer("export")

    def finish(self) -> None:
        """The run completed: close the last stage and count the exported volume."""
        self._timer.finish()
        record_volume("export", rows=self.state.rows, nbytes=self.state.bytes)

    async def stage(self, name: str, **extra: Any) -> None:
        self._timer.enter(name)
        self.state.stage = name
        self.state.extra.update(extra)
        await self.flush()

    async def batch(self, *, rows: int = 0, nbytes: int = 0, objects: int = 0) -> None:
        """Count one finished batch, flush now and then, raise if cancelled."""
        self.state.rows += rows
        self.state.bytes += nbytes
        self.state.objects += objects
        self._pending += 1
        if self._pending >= self._every:
            await self.flush()
        elif await self._sink.cancel_requested():
            raise ExportCancelled

    async def flush(self) -> None:
        self._pending = 0
        await self._sink.publish(self.state.stage, self.state.as_json())
        if await self._sink.cancel_requested():
            raise ExportCancelled
