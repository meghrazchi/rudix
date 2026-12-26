"""Record activity of calls that have no database transaction open (the MCP surface).

Events go to a bounded in-memory buffer; one background task per process writes them, one
short transaction per organization, so the MCP response never waits and at most one pooled
connection is used. A full buffer drops the event and counts it. Events still in memory when
the process dies are lost: MCP tools are read-only by default and nothing else records the
call durably that an outbox row could be tied to (documented in docs/13).
"""

from __future__ import annotations

import asyncio
from collections import deque
from collections.abc import Callable
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.application.ai_security import gate
from app.application.ai_security.emit import enqueue_events, report_failure
from app.core.config import settings
from app.db.session import SessionLocal
from app.db.tenant_context import bind_worker_tenant
from app.domains.ai_security.schemas.activity import ActivityEventPayload

SOURCE = "mcp"
_MAX_PER_ORGANIZATION = 100


class DetachedEmitter:
    def __init__(self, session_factory: Callable[[], Any] = SessionLocal) -> None:
        self._session_factory = session_factory
        self._buffer: deque[tuple[UUID, ActivityEventPayload]] = deque()
        self._task: asyncio.Task[None] | None = None

    def submit(self, organization_id: UUID, build: Callable[[], ActivityEventPayload]) -> bool:
        """Queue one event; returns at once and never raises."""
        if gate.remembered(organization_id) is False:
            return False
        try:
            if len(self._buffer) >= settings.ai_security_detached_buffer_size:
                raise OverflowError("activity buffer is full")
            self._buffer.append((organization_id, build()))
            if self._task is None or self._task.done():
                self._task = asyncio.get_running_loop().create_task(self._run())
        except Exception as exc:
            report_failure(SOURCE, organization_id, exc)
            return False
        return True

    async def drain(self) -> None:
        """Wait until the buffer is written (shutdown and tests)."""
        if self._task is not None:
            await self._task

    async def close(self, timeout: float = 5.0) -> None:
        """Best effort at shutdown: write what is buffered, but never hold the exit up.

        A writer that was cancelled, or belongs to another event loop, must not stop the rest
        of the shutdown, so its outcome is not raised here.
        """
        task = self._task
        if task is None or task.done() or task.get_loop() is not asyncio.get_running_loop():
            return
        _, pending = await asyncio.wait({task}, timeout=timeout)
        if pending:
            task.cancel()
            report_failure(SOURCE, None, TimeoutError("activity buffer was not written"))

    async def _run(self) -> None:
        while self._buffer:
            organization_id = self._buffer[0][0]
            taken: list[ActivityEventPayload] = []
            kept: deque[tuple[UUID, ActivityEventPayload]] = deque()
            for owner, event in self._buffer:
                if owner == organization_id and len(taken) < _MAX_PER_ORGANIZATION:
                    taken.append(event)
                else:
                    kept.append((owner, event))
            self._buffer = kept
            try:
                await self._write(organization_id, taken)
            except Exception as exc:
                report_failure(SOURCE, organization_id, exc)

    async def _write(self, organization_id: UUID, events: list[ActivityEventPayload]) -> None:
        with bind_worker_tenant(organization_id):
            session: AsyncSession
            async with self._session_factory() as session:
                if not await gate.monitoring_enabled(session, organization_id):
                    return
                for event in events:
                    await enqueue_events(session, organization_id, [event])
                await session.commit()


detached_emitter = DetachedEmitter()
