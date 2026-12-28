"""Run lease of the evaluation run engine v2 (R18-02).

Only the delivery that holds the lease works on a run, so a redelivered task, a recovery
re-enqueue and a retry never run the same items (or delete each other's evaluation index) at
once. The lease is ``config.engine_state.lease = {owner, expires_at}``, taken, renewed and
released as compare-and-set under the run's row lock (``RunControlRepository.get`` with
``for_update``). A lease that is not renewed expires, and the next delivery takes it over.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.evaluations.repositories.run_control import (
    ENGINE_STATE_KEY,
    RunControlRepository,
    engine_state_of,
)

LEASE_KEY = "lease"


def _expiry(state: dict[str, Any]) -> datetime | None:
    lease = state.get(LEASE_KEY)
    raw = lease.get("expires_at") if isinstance(lease, dict) else None
    if not isinstance(raw, str):
        return None
    try:
        parsed = datetime.fromisoformat(raw)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def lease_owner(state: dict[str, Any]) -> str | None:
    lease = state.get(LEASE_KEY)
    owner = lease.get("owner") if isinstance(lease, dict) else None
    return owner if isinstance(owner, str) else None


def lease_is_live(state: dict[str, Any], *, now: datetime | None = None) -> bool:
    expires = _expiry(state)
    return expires is not None and expires > (now or datetime.now(UTC))


def lease_remaining_seconds(state: dict[str, Any], *, now: datetime | None = None) -> float:
    """Seconds until the lease expires (0 when there is none or it has expired)."""
    expires = _expiry(state)
    if expires is None:
        return 0.0
    return max(0.0, (expires - (now or datetime.now(UTC))).total_seconds())


class RunLeaseRepository:
    def __init__(self, control: RunControlRepository | None = None) -> None:
        self._control = control or RunControlRepository()

    async def _write(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        run_id: UUID,
        owner: str | None,
        ttl_seconds: int,
        take: bool,
    ) -> bool:
        run = await self._control.get(
            session, organization_id=organization_id, run_id=run_id, for_update=True
        )
        if run is None:
            return False
        now = datetime.now(UTC)
        state = engine_state_of(run)
        holder = lease_owner(state)
        mine = holder == owner and holder is not None
        if take and not (holder is None or mine or not lease_is_live(state, now=now)):
            return False
        if not take and not mine:
            return False
        config = dict(run.config) if isinstance(run.config, dict) else {}
        merged = dict(config.get(ENGINE_STATE_KEY) or {})
        if take:
            merged[LEASE_KEY] = {
                "owner": owner,
                "expires_at": (now + timedelta(seconds=ttl_seconds)).isoformat(),
            }
            run.heartbeat_at = now
        else:
            merged.pop(LEASE_KEY, None)
        config[ENGINE_STATE_KEY] = merged
        run.config = config
        await session.flush()
        return True

    async def acquire(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        run_id: UUID,
        owner: str,
        ttl_seconds: int,
    ) -> bool:
        """Take the lease when it is free, expired or already ours; renews it for ``owner``."""
        return await self._write(
            session,
            organization_id=organization_id,
            run_id=run_id,
            owner=owner,
            ttl_seconds=ttl_seconds,
            take=True,
        )

    async def release(
        self, session: AsyncSession, *, organization_id: UUID, run_id: UUID, owner: str
    ) -> bool:
        return await self._write(
            session,
            organization_id=organization_id,
            run_id=run_id,
            owner=owner,
            ttl_seconds=0,
            take=False,
        )
