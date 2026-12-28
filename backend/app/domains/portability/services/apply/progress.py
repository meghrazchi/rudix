"""Checkpoint and cancellation of an apply run (R17-07).

The checkpoint lives on ``workspace_portability_jobs.checkpoint``: per archive part how many
rows were read and kept, the identity map, the counters, and the last table and key. Every
batch is committed before its checkpoint is written, and every insert is idempotent, so a crash
between the two only repeats one batch. The job row is updated in its own short transaction.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.metrics_portability import StageTimer
from app.db.tenant_context import bind_session_tenant
from app.models.portability import WorkspacePortabilityJob

PHASE = "apply"
SessionFactory = Callable[[], AsyncSession]


class ImportCancelled(Exception):
    """``cancel_requested_at`` was set on the job."""


@dataclass(slots=True)
class PartProgress:
    raw: int = 0
    kept: int = 0
    done: bool = False


@dataclass(slots=True)
class ApplyState:
    target_org: UUID | None = None
    parts: dict[str, PartProgress] = field(default_factory=dict)
    counters: dict[str, int] = field(default_factory=dict)
    identity: dict[str, Any] = field(default_factory=dict)
    last_table: str | None = None
    last_key: str | None = None
    steps_done: list[str] = field(default_factory=list)

    def part(self, name: str) -> PartProgress:
        return self.parts.setdefault(name, PartProgress())

    def add(self, counter: str, amount: int = 1) -> None:
        self.counters[counter] = self.counters.get(counter, 0) + amount

    def to_json(self) -> dict[str, Any]:
        return {
            "phase": PHASE,
            "target_org": str(self.target_org) if self.target_org else None,
            "parts": {k: [p.raw, p.kept, p.done] for k, p in self.parts.items()},
            "counters": dict(self.counters),
            "identity": self.identity,
            "table": self.last_table,
            "last_key": self.last_key,
            "steps_done": list(self.steps_done),
        }

    @classmethod
    def from_json(cls, data: dict[str, Any] | None) -> ApplyState:
        state = cls()
        if not data or data.get("phase") != PHASE:
            return state
        target = data.get("target_org")
        state.target_org = UUID(target) if target else None
        state.parts = {k: PartProgress(*v) for k, v in dict(data.get("parts") or {}).items()}
        state.counters = {k: int(v) for k, v in dict(data.get("counters") or {}).items()}
        state.identity = dict(data.get("identity") or {})
        state.last_table = data.get("table")
        state.last_key = data.get("last_key")
        state.steps_done = list(data.get("steps_done") or [])
        return state


class Control:
    """Writes the checkpoint and progress, and stops the run when cancellation is requested."""

    def __init__(self, factory: SessionFactory, acting_org: UUID, job_id: UUID) -> None:
        self._factory = factory
        self._org = acting_org
        self._job = job_id
        self.timer = StageTimer("import_apply")

    def _session(self) -> AsyncSession:
        session = self._factory()
        bind_session_tenant(session, self._org)
        return session

    async def update(self, **values: Any) -> None:
        if "stage" in values:
            self.timer.enter(str(values["stage"]))
        async with self._session() as session:
            await session.execute(
                update(WorkspacePortabilityJob)
                .where(
                    WorkspacePortabilityJob.id == self._job,
                    WorkspacePortabilityJob.organization_id == self._org,
                )
                .values(updated_at=datetime.now(UTC), **values)
            )
            await session.commit()

    async def cancel_requested(self) -> bool:
        async with self._session() as session:
            value = (
                await session.execute(
                    select(WorkspacePortabilityJob.cancel_requested_at).where(
                        WorkspacePortabilityJob.id == self._job,
                        WorkspacePortabilityJob.organization_id == self._org,
                    )
                )
            ).scalar_one_or_none()
        return value is not None

    async def batch_done(self, state: ApplyState, *, rows: int = 0) -> None:
        """Persist the checkpoint after a committed batch; raise when cancelled."""
        state.add("rows", rows)
        await self.update(
            checkpoint_json=state.to_json(), records_processed=state.counters.get("rows", 0)
        )
        if await self.cancel_requested():
            raise ImportCancelled
