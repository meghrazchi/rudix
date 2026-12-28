"""Delete judge verdicts older than the retention window (R18-06), one bounded batch per
beat of ``evaluations.runs.recover`` (its maintenance session)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from app.core.config import settings
from app.domains.evaluations.repositories.judge import JudgeRepository

_repo = JudgeRepository()
PRUNE_BATCH = 1000


async def prune_judge_cache(session: Any, *, now: datetime | None = None) -> int:
    before = (now or datetime.now(UTC)) - timedelta(
        days=settings.evaluation_judge_cache_retention_days
    )
    deleted = await _repo.prune_cache(session, before=before, limit=PRUNE_BATCH)
    await session.commit()
    return deleted
