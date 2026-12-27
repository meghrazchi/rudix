"""Heartbeat and stall limit of a run, beside whatever the run waits for.

While a run works, a second task writes ``heartbeat_at`` in transactions of its own, so a slow
call does not make the run look abandoned. It stops the run when another worker took the lease
or when nothing was committed for ``CONNECTOR_SYNC_STALL_SECONDS``: a worker that is alive but
stuck must not look healthy. A run on a session the caller holds has no pulse: nobody else
sees its rows before the caller commits.
"""

from __future__ import annotations

import asyncio
import time
from contextlib import suppress
from datetime import UTC, datetime
from types import TracebackType

from app.core.config import settings
from app.core.logging import get_logger
from app.domains.connectors.services.sync import lease
from app.domains.connectors.services.sync.context import RunContext
from app.domains.connectors.services.sync.errors import NoProgressError
from app.domains.connectors.services.sync.scope import SyncScope

BEAT_SECONDS = 15.0

_logger = get_logger("connectors.sync_engine")


class Pulse:
    def __init__(self, scope: SyncScope, ctx: RunContext) -> None:
        self.scope = scope
        self.ctx = ctx
        self._worker: asyncio.Task | None = None
        self._beats: asyncio.Task | None = None
        self._reason: Exception | None = None
        self._closed = False

    async def __aenter__(self) -> Pulse:
        if not self.scope.shared:
            self._worker = asyncio.current_task()
            self._beats = asyncio.create_task(self._run())
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self._closed = True
        if self._beats is not None:
            self._beats.cancel()
            with suppress(asyncio.CancelledError):
                await self._beats
        if self._reason is not None and self._worker is not None:
            self._worker.uncancel()
            raise self._reason from None

    async def _run(self) -> None:
        while True:
            await asyncio.sleep(BEAT_SECONDS)
            silent = time.monotonic() - self.ctx.progressed
            if silent > settings.connector_sync_stall_seconds:
                self._stop(NoProgressError(f"Nothing was synced for {int(silent / 60)} minutes."))
                return
            try:
                async with self.scope.transaction() as session:
                    await lease.owned_update(
                        session,
                        run_id=self.ctx.run_id,
                        owner=self.ctx.owner,
                        values={"heartbeat_at": datetime.now(UTC)},
                    )
            except lease.LeaseLostError as exc:
                self._stop(exc)
                return
            except Exception as exc:  # the next beat tries again
                _logger.warning(
                    "connector.sync.heartbeat_failed",
                    sync_run_id=str(self.ctx.run_id),
                    organization_id=str(self.ctx.organization_id),
                    error=type(exc).__name__,
                )

    def _stop(self, reason: Exception) -> None:
        if self._closed or self._worker is None:
            return
        self._reason = reason
        self._worker.cancel()
