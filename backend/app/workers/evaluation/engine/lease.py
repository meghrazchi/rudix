"""Hold the run lease for one delivery (R18-02).

``async with hold_lease(...) as lease``: ``lease.acquired`` says whether this delivery owns the
run. While held, a background task renews the lease (and the run heartbeat) about every third
of its length, so a long corpus preparation or a retrying item keeps it. If a renewal finds the
lease taken by another delivery, ``lease.lost`` turns true and the work stops at the next
check. The lease is released on exit.
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from uuid import UUID, uuid4

from celery.exceptions import SoftTimeLimitExceeded

from app.core.config import settings
from app.core.logging import get_logger
from app.domains.evaluations.repositories.run_lease import RunLeaseRepository
from app.workers.evaluation import facade

logger = get_logger("evaluation.lease")
_leases = RunLeaseRepository()
_sleep = asyncio.sleep  # a seam for tests


class LeaseLostError(Exception):
    """Another delivery took the run over; this one must stop without finalizing."""


@dataclass
class Lease:
    organization_id: UUID
    run_id: UUID
    owner: str
    acquired: bool = False
    lost: bool = False
    released: bool = False
    keeper: asyncio.Task[None] | None = field(default=None, repr=False)

    def check(self) -> None:
        if self.lost:
            raise LeaseLostError(str(self.run_id))

    async def release(self) -> None:
        """Stop renewing and hand the lease back (idempotent). Called before the next slice
        is enqueued, so that delivery finds the run free."""
        if self.released:
            return
        self.released = True
        if self.keeper is not None:
            self.keeper.cancel()
            await asyncio.gather(self.keeper, return_exceptions=True)
        if self.acquired and not self.lost:
            async with facade().SessionLocal() as session:
                await _leases.release(
                    session,
                    organization_id=self.organization_id,
                    run_id=self.run_id,
                    owner=self.owner,
                )
                await session.commit()


async def _take(lease: Lease) -> bool:
    async with facade().SessionLocal() as session:
        ok = await _leases.acquire(
            session,
            organization_id=lease.organization_id,
            run_id=lease.run_id,
            owner=lease.owner,
            ttl_seconds=settings.evaluation_run_lease_seconds,
        )
        await session.commit()
    return ok


async def _keep(lease: Lease) -> None:
    interval = max(1.0, settings.evaluation_run_lease_seconds / 3)
    while True:
        await _sleep(interval)
        try:
            if not await _take(lease):
                lease.lost = True
                logger.warning("evaluation.lease.lost", run_id=str(lease.run_id))
                return
        except SoftTimeLimitExceeded:
            # The task is out of time: stop renewing so the lease can expire.
            lease.lost = True
            raise
        except Exception as exc:  # a missed renewal is retried before the lease expires
            logger.warning("evaluation.lease.renew_failed", error=exc.__class__.__name__)


@contextlib.asynccontextmanager
async def hold_lease(*, organization_id: UUID, run_id: UUID) -> AsyncIterator[Lease]:
    lease = Lease(organization_id=organization_id, run_id=run_id, owner=uuid4().hex)
    lease.acquired = await _take(lease)
    if lease.acquired:
        lease.keeper = asyncio.create_task(_keep(lease))
    try:
        yield lease
    finally:
        await lease.release()
