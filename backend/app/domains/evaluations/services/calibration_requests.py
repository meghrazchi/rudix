"""Ask for a calibration run: counted against the evaluation quota, run by a worker."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.evaluations.repositories.judge import JudgeRepository
from app.domains.evaluations.services.calibration import CalibrationError
from app.domains.quota.schemas.quota_schemas import QuotaType
from app.domains.quota.services.plan_enforcement_service import plan_enforcement_service

_repo = JudgeRepository()


async def request_calibration(
    session: AsyncSession,
    *,
    organization_id: UUID,
    user_id: UUID | None,
    enqueue: Callable[..., Any],
) -> str:
    """Check and record the evaluation quota, commit, then enqueue
    ``evaluations.judge.calibrate``. Raises the quota's 403 like a run does."""
    if not await _repo.count_examples(session, organization_id=organization_id):
        raise CalibrationError("the calibration set is empty")
    await plan_enforcement_service.ensure_within_limit(
        session,
        organization_id=organization_id,
        quota_type=QuotaType.evaluations,
        requested_amount=1,
        resource="evaluation runs",
        guidance="Upgrade your plan or reduce evaluation usage.",
    )
    await plan_enforcement_service.record_usage(
        session, organization_id=organization_id, quota_type=QuotaType.evaluations, amount=1
    )
    await session.commit()
    calibration_id = str(uuid4())
    await asyncio.to_thread(
        enqueue,
        str(organization_id),
        calibration_id,
        user_id=str(user_id) if user_id else None,
    )
    return calibration_id
