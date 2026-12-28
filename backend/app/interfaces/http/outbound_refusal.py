"""Answer a request whose content the outbound guard refused (1.9.0, R19-07)."""

from __future__ import annotations

from fastapi import HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.ai_security.outbound_guard import Verdict


async def refuse_or_continue(session: AsyncSession, verdict: Verdict | None) -> None:
    """403 for a policy, 503 when the check did not finish; the record of it is kept."""
    if verdict is None or not verdict.refused:
        return
    await session.commit()
    raise HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE
        if verdict.unchecked
        else status.HTTP_403_FORBIDDEN,
        detail={"code": verdict.code, "message": verdict.message},
    )
