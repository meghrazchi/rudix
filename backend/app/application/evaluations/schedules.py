"""Create, change and delete evaluation schedules (R18-11)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.evaluations.run_options import resolve_run_options, unprocessable
from app.auth.dependencies import ensure_document_ids_access
from app.auth.models import AuthenticatedPrincipal
from app.core.config import settings
from app.domains.admin.services.audit_service import AuditLogService
from app.domains.evaluations.repositories import schedules as repository
from app.domains.evaluations.repositories.evaluations import EvaluationRepository
from app.domains.evaluations.schemas.evaluations import EvaluationRunConfig
from app.domains.evaluations.schemas.schedules import (
    ScheduleCreateRequest,
    ScheduleResponse,
    ScheduleUpdateRequest,
)
from app.domains.evaluations.services.schedule_times import (
    ScheduleTimeError,
    minimum_gap_minutes,
    next_run_after,
    parse_cron,
)
from app.models.evaluation_schedule import EvaluationSchedule

_evaluations = EvaluationRepository()
_audit = AuditLogService()


def _not_found(what: str) -> HTTPException:
    return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"{what} not found")


def to_response(row: EvaluationSchedule) -> ScheduleResponse:
    return ScheduleResponse(
        schedule_id=str(row.id),
        evaluation_set_id=str(row.evaluation_set_id),
        owner_id=str(row.owner_id) if row.owner_id else None,
        name=row.name,
        cron=row.cron,
        timezone=row.timezone,
        enabled=row.enabled,
        disabled_reason=row.disabled_reason,
        next_run_at=row.next_run_at,
        last_run_at=row.last_run_at,
        last_run_id=str(row.last_run_id) if row.last_run_id else None,
        last_error_code=row.last_error_code,
        config=EvaluationRunConfig.model_validate(row.config or {}),
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def checked_next_run(cron: str, timezone: str) -> datetime:
    """The first tick, after refusing expressions that fire too often."""
    try:
        gap = minimum_gap_minutes(parse_cron(cron))
        if gap < settings.evaluation_schedule_min_interval_minutes:
            raise unprocessable(
                "interval_too_short",
                "Runs must be at least "
                f"{settings.evaluation_schedule_min_interval_minutes} minutes apart",
            )
        return next_run_after(cron, timezone, datetime.now(tz=UTC))
    except ScheduleTimeError as exc:
        raise unprocessable(exc.code, str(exc)) from exc


async def _check_config(
    session: AsyncSession,
    *,
    principal: AuthenticatedPrincipal,
    organization_id: UUID,
    evaluation_set_id: UUID,
    config: EvaluationRunConfig,
) -> None:
    """The same access and option rules a run started now would meet."""
    evaluation_set = await _evaluations.get_evaluation_set(
        session, evaluation_set_id=evaluation_set_id, organization_id=organization_id
    )
    if evaluation_set is None:
        raise _not_found("Evaluation set")
    await ensure_document_ids_access(
        document_ids=config.selected_document_ids, principal=principal, db_session=session
    )
    await resolve_run_options(
        session,
        organization_id=organization_id,
        evaluation_set=evaluation_set,
        config=config,
        dry_run=False,
    )


async def _record(
    session: AsyncSession,
    *,
    organization_id: UUID,
    user_id: UUID | None,
    action: str,
    schedule_id: UUID,
    request_id: str | None,
    metadata: dict[str, Any],
) -> None:
    await _audit.record(
        session,
        organization_id=organization_id,
        user_id=user_id,
        action=action,
        resource_type="evaluation_schedule",
        resource_id=schedule_id,
        request_id=request_id,
        metadata=metadata,
    )


async def create(
    session: AsyncSession,
    *,
    principal: AuthenticatedPrincipal,
    organization_id: UUID,
    user_id: UUID | None,
    payload: ScheduleCreateRequest,
    request_id: str | None,
) -> EvaluationSchedule:
    try:
        evaluation_set_id = UUID(payload.evaluation_set_id)
    except ValueError as exc:
        raise _not_found("Evaluation set") from exc
    await _check_config(
        session,
        principal=principal,
        organization_id=organization_id,
        evaluation_set_id=evaluation_set_id,
        config=payload.config,
    )
    next_run_at = checked_next_run(payload.cron, payload.timezone)
    existing = await repository.count_for_update(session, organization_id=organization_id)
    if existing >= settings.evaluation_max_schedules_per_org:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "schedule_limit_reached", "message": "Too many schedules"},
        )
    row = EvaluationSchedule(
        organization_id=organization_id,
        evaluation_set_id=evaluation_set_id,
        owner_id=user_id,
        name=payload.name,
        config=payload.config.model_dump(mode="json", exclude_defaults=True),
        cron=payload.cron,
        timezone=payload.timezone,
        enabled=payload.enabled,
        next_run_at=next_run_at if payload.enabled else None,
    )
    session.add(row)
    await session.flush()
    await _record(
        session,
        organization_id=organization_id,
        user_id=user_id,
        action="evaluation.schedule.created",
        schedule_id=row.id,
        request_id=request_id,
        metadata={"evaluation_set_id": str(evaluation_set_id), "enabled": row.enabled},
    )
    await session.commit()
    await session.refresh(row)
    return row


async def update(
    session: AsyncSession,
    *,
    principal: AuthenticatedPrincipal,
    organization_id: UUID,
    user_id: UUID | None,
    schedule_id: UUID,
    payload: ScheduleUpdateRequest,
    request_id: str | None,
) -> EvaluationSchedule:
    row = await repository.get(session, organization_id=organization_id, schedule_id=schedule_id)
    if row is None:
        raise _not_found("Evaluation schedule")
    config = payload.config or EvaluationRunConfig.model_validate(row.config or {})
    cron = payload.cron or row.cron
    timezone = payload.timezone or row.timezone
    enabled = row.enabled if payload.enabled is None else payload.enabled
    # Disabling needs no valid configuration: a broken schedule must be stoppable.
    if enabled:
        await _check_config(
            session,
            principal=principal,
            organization_id=organization_id,
            evaluation_set_id=row.evaluation_set_id,
            config=config,
        )
    row.next_run_at = checked_next_run(cron, timezone) if enabled else None
    row.cron, row.timezone, row.enabled = cron, timezone, enabled
    row.name = payload.name or row.name
    row.config = config.model_dump(mode="json", exclude_defaults=True)
    row.owner_id = user_id
    if enabled:
        row.disabled_reason, row.last_error_code = None, None
    await _record(
        session,
        organization_id=organization_id,
        user_id=user_id,
        action="evaluation.schedule.updated",
        schedule_id=row.id,
        request_id=request_id,
        metadata={"fields": sorted(payload.model_fields_set), "enabled": enabled},
    )
    await session.commit()
    await session.refresh(row)
    return row


async def delete(
    session: AsyncSession,
    *,
    organization_id: UUID,
    user_id: UUID | None,
    schedule_id: UUID,
    request_id: str | None,
) -> None:
    row = await repository.get(session, organization_id=organization_id, schedule_id=schedule_id)
    if row is None:
        raise _not_found("Evaluation schedule")
    await session.delete(row)
    await _record(
        session,
        organization_id=organization_id,
        user_id=user_id,
        action="evaluation.schedule.deleted",
        schedule_id=schedule_id,
        request_id=request_id,
        metadata={},
    )
    await session.commit()
