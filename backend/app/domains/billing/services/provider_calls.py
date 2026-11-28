"""No pooled database connection is held across a payment provider call (0.9.0, R09-03).

A provider call can take ``BILLING_PROVIDER_TIMEOUT_SECONDS`` per attempt, with retries; an
open transaction would keep a pooled connection (and any row or index locks it took) for
that long. Callers end the transaction first. Billing sessions use
``expire_on_commit=False``, so loaded rows stay readable, and the next statement opens a
new transaction whose ``after_begin`` listener re-applies the bound tenant.
"""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession


async def release_before_provider_call(session: AsyncSession) -> None:
    """Commit the open transaction (reads, or writes that must persist anyway)."""
    if session.in_transaction():
        await session.commit()
