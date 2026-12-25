"""Cancel, retry and re-run of an evaluation run (R18-09)."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.evaluations.run_creation import (
    create_and_enqueue,
    enqueue_evaluation,
    ensure_can_start,
)
from app.application.evaluations.run_options import (
    engine_v2_enabled,
    pinned_version,
    require_priced_models,
)
from app.auth.dependencies import ensure_document_ids_access
from app.auth.models import AuthenticatedPrincipal
from app.domains.admin.services.audit_service import AuditLogService
from app.domains.evaluations.repositories.evaluations import EvaluationRepository
from app.domains.evaluations.repositories.run_api import reset_errored_items
from app.domains.evaluations.repositories.run_control import (
    ENGINE_KEY,
    ENGINE_V2,
    RunControlRepository,
    run_engine_of,
)
from app.domains.evaluations.repositories.run_items import RunItemRepository
from app.domains.evaluations.schemas.evaluations import EvaluationRunConfig
from app.domains.quota.schemas.quota_schemas import QuotaType
from app.domains.quota.services.plan_enforcement_service import PlanEnforcementService
from app.models.enums import EvaluationRunStatus as RunStatus
from app.models.evaluation import EvaluationRun

# What belongs to one execution and is not part of the configuration.
_EXECUTION_KEYS = (
    ENGINE_KEY,
    "engine_state",
    "metrics_summary",
    "metric_options_effective",
    "idempotency",
    "dataset_draft",
    "dataset_split",
)
_TERMINAL = (RunStatus.completed.value, RunStatus.failed.value, RunStatus.cancelled.value)
_control = RunControlRepository()
_items = RunItemRepository()


def _conflict(code: str, message: str) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_409_CONFLICT, detail={"code": code, "message": message}
    )


async def cancel_run(
    session: AsyncSession,
    *,
    organization_id: UUID,
    user_id: UUID | None,
    run: EvaluationRun,
    actor: Mapping[str, str],
    request_id: str | None,
    audit_log_service: AuditLogService,
) -> str:
    """The run's status after the request; a finished run stays as it is."""
    if run.status in _TERMINAL:
        return run.status
    if run_engine_of(run) != ENGINE_V2:
        # A queued run without a marker can still be given to engine v2, which honours it.
        if not (
            run.status == RunStatus.queued.value
            and run_engine_of(run) is None
            and await engine_v2_enabled(session, organization_id)
        ):
            raise _conflict("cancel_not_supported", "Only runs on engine v2 can be cancelled")
        await _control.merge_config(
            session,
            organization_id=organization_id,
            run_id=run.id,
            patch={ENGINE_KEY: ENGINE_V2},
        )
    result = await _control.request_cancel(session, organization_id=organization_id, run_id=run.id)
    if result == RunStatus.cancelled.value:
        # A queued retry has items waiting that no worker will take.
        await _items.skip_pending(session, organization_id=organization_id, run_id=run.id)
    await audit_log_service.record(
        session,
        organization_id=organization_id,
        user_id=user_id,
        action="evaluation.run.cancel_requested",
        resource_type="evaluation_run",
        resource_id=run.id,
        request_id=request_id,
        metadata={"status": result, **actor},
    )
    await session.commit()
    return str(result)


async def _check_documents(
    session: AsyncSession, principal: AuthenticatedPrincipal, config: Mapping[str, Any]
) -> None:
    """Who starts work again must still be allowed to open the selected documents."""
    await ensure_document_ids_access(
        document_ids=list(config.get("selected_document_ids") or []),
        principal=principal,
        db_session=session,
    )


async def retry_errored(
    session: AsyncSession,
    *,
    principal: AuthenticatedPrincipal,
    organization_id: UUID,
    user_id: UUID | None,
    run: EvaluationRun,
    actor: Mapping[str, str],
    request_id: str | None,
    evaluation_repository: EvaluationRepository,
    audit_log_service: AuditLogService,
    plan_enforcement_service: PlanEnforcementService,
    run_evaluation_task: Any,
) -> str:
    """Queue the same run again for what it did not measure: errored items and those a
    stop (cancel, budget, error rate) skipped."""
    if run_engine_of(run) != ENGINE_V2:
        raise _conflict("retry_not_supported", "Only runs on engine v2 can be retried")
    if run.status not in _TERMINAL:
        raise _conflict("run_not_finished", "The run has not finished")
    open_items = await _items.count_retryable(
        session, organization_id=organization_id, run_id=run.id
    )
    if not open_items:
        raise _conflict("nothing_to_retry", "The run has no errored or skipped items")
    await _check_documents(session, principal, run.config or {})
    await ensure_can_start(
        session,
        organization_id=organization_id,
        evaluation_set_id=run.evaluation_set_id,
        evaluation_repository=evaluation_repository,
        plan_enforcement_service=plan_enforcement_service,
    )
    run_id = run.id
    # One conditional update: of two concurrent retries only one wins.
    moved = await session.execute(
        update(EvaluationRun)
        .where(
            EvaluationRun.id == run_id,
            EvaluationRun.organization_id == organization_id,
            EvaluationRun.status.in_(_TERMINAL),
        )
        .values(
            status=RunStatus.queued.value,
            outcome=None,
            error_code=None,
            completed_at=None,
            cancel_requested_at=None,
            heartbeat_at=None,
        )
        .execution_options(synchronize_session=False)
    )
    if getattr(moved, "rowcount", 0) != 1:
        raise _conflict("run_not_finished", "The run has not finished")
    await reset_errored_items(session, organization_id=organization_id, run_id=run_id)
    # The evaluation index went with the last execution: targets are prepared again.
    state: dict[str, Any] = {"stop_reason": None, "targets": {}, "cleanups": [], "recoveries": 0}
    if user_id is not None:
        state["user_id"] = str(user_id)
    await _control.merge_config(
        session,
        organization_id=organization_id,
        run_id=run_id,
        patch={},
        state_patch=state,
        touch_heartbeat=True,
    )
    await plan_enforcement_service.record_usage(
        session, organization_id=organization_id, quota_type=QuotaType.evaluations, amount=1
    )
    await audit_log_service.record(
        session,
        organization_id=organization_id,
        user_id=user_id,
        action="evaluation.run.retried",
        resource_type="evaluation_run",
        resource_id=run_id,
        request_id=request_id,
        metadata={"items": open_items, **actor},
    )
    await session.commit()
    await enqueue_evaluation(
        session,
        run_id=run_id,
        organization_id=organization_id,
        user_id=user_id,
        actor=actor,
        request_id=request_id,
        evaluation_repository=evaluation_repository,
        audit_log_service=audit_log_service,
        run_evaluation_task=run_evaluation_task,
    )
    return RunStatus.queued.value


async def rerun(
    session: AsyncSession,
    *,
    principal: AuthenticatedPrincipal,
    organization_id: UUID,
    user_id: UUID | None,
    source: EvaluationRun,
    actor: Mapping[str, str],
    request_id: str | None,
    evaluation_repository: EvaluationRepository,
    audit_log_service: AuditLogService,
    plan_enforcement_service: PlanEnforcementService,
    run_evaluation_task: Any,
) -> EvaluationRun:
    """A new run with the same configuration and, when it was pinned, the same version."""
    config = {
        key: value for key, value in (source.config or {}).items() if key not in _EXECUTION_KEYS
    }
    await _check_documents(session, principal, config)
    if await engine_v2_enabled(session, organization_id):
        config[ENGINE_KEY] = ENGINE_V2
    elif any(config.get(key) for key in ("trials", "executor", "split", "max_cost_usd")):
        raise _conflict("requires_run_engine_v2", "This run needs the evaluation run engine v2")
    if config.get("max_cost_usd") is not None:
        # Prices and the configured models may have changed since the source run.
        await require_priced_models(
            session,
            organization_id=organization_id,
            config=EvaluationRunConfig(
                executor=config.get("executor"),
                max_cost_usd=config["max_cost_usd"],
                metric_options=dict(config.get("metric_options") or {}),
            ),
        )
    version_id = None
    if source.dataset_version_id is not None and config.get(ENGINE_KEY) == ENGINE_V2:
        version_id = await pinned_version(
            session,
            evaluation_set_id=source.evaluation_set_id,
            version_id=source.dataset_version_id,
        )
    await ensure_can_start(
        session,
        organization_id=organization_id,
        evaluation_set_id=source.evaluation_set_id,
        evaluation_repository=evaluation_repository,
        plan_enforcement_service=plan_enforcement_service,
    )
    return await create_and_enqueue(
        session,
        organization_id=organization_id,
        user_id=user_id,
        evaluation_set_id=source.evaluation_set_id,
        config_payload=config,
        prompt_template_version_id=source.prompt_template_version_id,
        dataset_version_id=version_id,
        parent_run_id=source.id,
        audit_metadata={"parent_run_id": str(source.id)},
        actor=actor,
        request_id=request_id,
        evaluation_repository=evaluation_repository,
        audit_log_service=audit_log_service,
        plan_enforcement_service=plan_enforcement_service,
        run_evaluation_task=run_evaluation_task,
    )
