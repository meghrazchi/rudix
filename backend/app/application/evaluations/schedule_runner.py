"""The beat poll of evaluation schedules (R18-11).

A tick is claimed by moving ``next_run_at`` from its old value to the next tick after now, so
two beats or a redelivered poll start one run, and ticks missed while nothing polled collapse
into one. The claim commits together with the run. The run goes through the API's workflow as
the schedule's owner with the permissions the owner has now.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.evaluations.workflows import trigger_evaluation_workflow
from app.core.config import settings
from app.core.logging import get_logger
from app.core.metrics_evaluation import record_schedule_tick
from app.db.session import SessionLocal, maintenance_session
from app.db.tenant_context import tenant_context_scope
from app.domains.admin.services.audit_service import AuditLogService
from app.domains.admin.services.feature_flag_service import FeatureFlagService
from app.domains.evaluations.repositories import schedules as repository
from app.domains.evaluations.repositories.evaluations import EvaluationRepository
from app.domains.evaluations.schemas.evaluations import (
    EvaluationRunConfig,
    RunEvaluationRequest,
    RunEvaluationResponse,
)
from app.domains.evaluations.services.schedule_times import ScheduleTimeError, next_run_after
from app.domains.notifications.repositories.notifications import NotificationRepository
from app.domains.quota.services.plan_enforcement_service import PlanEnforcementService
from app.models.enums import NotificationEventType, NotificationSeverity
from app.workers.base_task import PermanentTaskError
from app.workers.evaluation.principal import EvaluationPrincipal, resolve_evaluation_principal

FLAG_NAME = "evaluation_schedules"
SessionFactory = Callable[[], Any]

logger = get_logger("evaluation.schedules")
_flags = FeatureFlagService()
_evaluations = EvaluationRepository()
_audit = AuditLogService()
_notifications = NotificationRepository()
_plans = PlanEnforcementService()


async def _owner(
    session: AsyncSession, *, organization_id: UUID, owner_id: UUID | None
) -> EvaluationPrincipal | None:
    """The owner as they are now. ``None`` when they are gone or may not run evaluations.

    A missing owner must be refused here: without a user id the worker's resolver answers
    with a synthetic admin, which is meant for machine credentials only."""
    if owner_id is None:
        return None
    try:
        return await resolve_evaluation_principal(
            session,
            organization_id=organization_id,
            user_id=str(owner_id),
            evaluation_run_id=uuid4(),
        )
    except PermanentTaskError:
        return None


async def _settle(
    session: AsyncSession,
    *,
    organization_id: UUID,
    schedule_id: UUID,
    following: datetime | None,
    error_code: str,
    disable: bool = False,
    owner_id: UUID | None = None,
    name: str = "",
    notify: bool = True,
) -> None:
    """Record a tick that started nothing and tell the owner."""
    values: dict[str, Any] = {"next_run_at": following, "last_error_code": error_code}
    if disable:
        values |= {"enabled": False, "next_run_at": None, "disabled_reason": error_code}
        await _audit.record(
            session,
            organization_id=organization_id,
            user_id=None,
            action="evaluation.schedule.disabled",
            resource_type="evaluation_schedule",
            resource_id=schedule_id,
            request_id=None,
            metadata={"reason": error_code},
        )
    await repository.patch(
        session, organization_id=organization_id, schedule_id=schedule_id, values=values
    )
    if notify and owner_id is not None:
        await _notifications.create_notification(
            session,
            organization_id=organization_id,
            user_id=owner_id,
            event_type=NotificationEventType.evaluation_failed,
            severity=NotificationSeverity.warning,
            title="Schedule disabled" if disable else "Scheduled evaluation did not start",
            message=(
                f"The schedule '{name}' was disabled ({error_code})."
                if disable
                else f"A run of the schedule '{name}' was skipped ({error_code})."
            ),
            href="/evaluations/schedules",
            source_id=str(schedule_id),
        )
    await session.commit()
    record_schedule_tick("disabled" if "enabled" in values else error_code)
    logger.info(
        "evaluation.schedule.not_started",
        schedule_id=str(schedule_id),
        organization_id=str(organization_id),
        error_code=error_code,
        disabled="enabled" in values,
    )


def _failure(exc: HTTPException) -> tuple[str, bool]:
    """(error code, disable) for a refusal of the run workflow."""
    code = exc.detail.get("code") if isinstance(exc.detail, dict) else None
    if code == "plan_limit_exceeded":  # a full quota is a 403: skip the tick only
        return "quota_exceeded", False
    if exc.status_code in (403, 404):
        return "access_denied", True
    if exc.status_code == 422:
        return "configuration_invalid", True
    if exc.status_code == 409:
        return "previous_run_active", False
    if exc.status_code >= 500:
        return "unavailable", False
    return "quota_exceeded", False


async def start_due(
    session: AsyncSession,
    *,
    organization_id: UUID,
    schedule_id: UUID,
    now: datetime,
    run_task: Any,
) -> None:
    row = await repository.get(session, organization_id=organization_id, schedule_id=schedule_id)
    if row is None or not row.enabled or row.next_run_at is None:
        return
    due = row.next_run_at
    if (due if due.tzinfo else due.replace(tzinfo=UTC)) > now:
        return
    # Plain values: the workflow commits or rolls back, which expires the row.
    owner_id, set_id, config = row.owner_id, row.evaluation_set_id, dict(row.config or {})
    previous, name, previous_error = row.last_run_id, row.name, row.last_error_code
    try:
        following: datetime | None = next_run_after(row.cron, row.timezone, now)
    except ScheduleTimeError:
        following = None
    claimed = await repository.patch(
        session,
        organization_id=organization_id,
        schedule_id=schedule_id,
        values={"next_run_at": following},
        expected={"next_run_at": due, "enabled": True},
    )
    if not claimed:
        await session.rollback()
        return

    async def settle(error_code: str, *, disable: bool = False, notify: bool = True) -> None:
        await _settle(
            session,
            organization_id=organization_id,
            schedule_id=schedule_id,
            following=following,
            error_code=error_code,
            disable=disable,
            owner_id=owner_id,
            name=name,
            # The same reason on every tick is told once, a disabled schedule always.
            notify=notify and (disable or error_code != previous_error),
        )

    created: list[UUID] = []

    async def remember(run_id: UUID) -> None:
        """In the run's transaction, so a crash cannot lose which run the schedule started."""
        await repository.patch(
            session,
            organization_id=organization_id,
            schedule_id=schedule_id,
            values={
                "last_run_at": now,
                "last_run_id": run_id,
                "notify_run_id": run_id,
                "last_error_code": None,
            },
        )
        created.append(run_id)

    if following is None:  # the stored expression or time zone can no longer be used
        await settle("configuration_invalid", disable=True)
        return
    if not await _flags.is_enabled(session, organization_id=organization_id, flag_name=FLAG_NAME):
        await settle("feature_disabled")
        return
    owner = await _owner(session, organization_id=organization_id, owner_id=owner_id)
    if owner is None:
        await settle("owner_not_allowed", disable=True)
        return
    if previous is not None and await repository.is_run_open(
        session, organization_id=organization_id, run_id=previous
    ):
        await settle("previous_run_active")
        return
    try:
        payload = RunEvaluationRequest(
            evaluation_set_id=str(set_id), config=EvaluationRunConfig.model_validate(config)
        )
    except ValueError:
        await settle("configuration_invalid", disable=True)
        return
    tick = int((due if due.tzinfo else due.replace(tzinfo=UTC)).timestamp())
    try:
        response = await trigger_evaluation_workflow(
            request_id=None,
            payload=payload,
            principal=owner.principal,
            organization_id=organization_id,
            user_id=owner.usage_user_id,
            db_session=session,
            evaluation_repository=_evaluations,
            audit_log_service=_audit,
            plan_enforcement_service=_plans,
            run_evaluation_task=run_task,
            actor_metadata={"evaluation_schedule_id": str(schedule_id)},
            idempotency_key=f"schedule:{schedule_id.hex}:{tick}",
            triggered_by="schedule",
            before_commit=remember,
        )
    except HTTPException as exc:
        await session.rollback()
        code, disable = _failure(exc)
        # A run that was stored is reported when it ends: no second message here.
        await settle(code, disable=disable, notify=not created)
        return
    assert isinstance(response, RunEvaluationResponse)  # never a dry run
    run_id = UUID(response.evaluation_run_id)
    await repository.patch(
        session,
        organization_id=organization_id,
        schedule_id=schedule_id,
        values={
            "next_run_at": following,
            "last_run_at": now,
            "last_run_id": run_id,
            "notify_run_id": run_id,
            "last_error_code": None,
        },
    )
    await session.commit()
    record_schedule_tick("started")
    logger.info(
        "evaluation.schedule.started",
        schedule_id=str(schedule_id),
        organization_id=str(organization_id),
        run_id=str(run_id),
    )


async def run_due_schedules(
    *,
    run_task: Any,
    now: datetime | None = None,
    session_factory: SessionFactory | None = None,
) -> dict[str, int]:
    """One bounded poll: report ended runs, then start due schedules."""
    from app.application.evaluations.schedule_reports import report_run

    current = now or datetime.now(tz=UTC)
    factory: SessionFactory = session_factory or SessionLocal
    async with (session_factory or maintenance_session)() as session:
        limit = settings.evaluation_schedule_batch_size
        ended = await repository.list_to_report(session, limit=limit)
        due = await repository.list_due(session, now=current, limit=limit)
    counts = {"reported": 0, "due": len(due), "errors": 0}
    for kind, organization_id, schedule_id in [
        *(("report", *key) for key in ended),
        *(("start", *key) for key in due),
    ]:
        try:
            with tenant_context_scope(organization_id):
                async with factory() as session:
                    if kind == "report":
                        counts["reported"] += await report_run(
                            session, organization_id=organization_id, schedule_id=schedule_id
                        )
                    else:
                        await start_due(
                            session,
                            organization_id=organization_id,
                            schedule_id=schedule_id,
                            now=current,
                            run_task=run_task,
                        )
        except Exception as exc:  # one schedule must not stop the others
            counts["errors"] += 1
            logger.warning(
                "evaluation.schedule.failed",
                schedule_id=str(schedule_id),
                organization_id=str(organization_id),
                error_type=type(exc).__name__,
            )
    return counts
