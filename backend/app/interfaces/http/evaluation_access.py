"""Who may view, run and review evaluations, and what the run routes share (R18-09)."""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.credential_scopes import credential_acts_for_user
from app.auth.dependencies import require_roles
from app.auth.models import AuthenticatedPrincipal
from app.auth.role_or_scope import require_roles_or_token_permissions
from app.db.session import get_db_session
from app.domains.api_keys.services.api_keys_service import EVALUATIONS_RUN_PERMISSION
from app.domains.evaluations.repositories.evaluations import EvaluationRepository
from app.domains.evaluations.repositories.run_control import engine_state_of, run_engine_of
from app.domains.evaluations.repositories.run_items import RunItemRepository
from app.domains.evaluations.schemas.evaluations import (
    RunProgress,
    RunTargetProgress,
    RunTotals,
)
from app.models.enums import EvaluationRunItemStatus as ItemStatus
from app.models.enums import OrganizationRole
from app.models.evaluation import EvaluationRun
from app.models.permissions import PermissionType
from app.rate_limit import RateLimitScope, enforce_rate_limit

_ADMINS = (OrganizationRole.owner.value, OrganizationRole.admin.value)
_EVERYONE = (*_ADMINS, OrganizationRole.member.value, OrganizationRole.viewer.value)
_repository = EvaluationRepository()
_items = RunItemRepository()

ViewPrincipal = Annotated[
    AuthenticatedPrincipal,
    Depends(
        require_roles_or_token_permissions(
            roles=_EVERYONE, token_permissions=(PermissionType.evaluations_view,)
        )
    ),
]
RunPrincipal = Annotated[
    AuthenticatedPrincipal,
    Depends(
        require_roles_or_token_permissions(
            roles=_ADMINS, token_permissions=(EVALUATIONS_RUN_PERMISSION,)
        )
    ),
]
# Reviewing, calibrating and pinning are decisions of people: no machine credential.
ReviewPrincipal = Annotated[AuthenticatedPrincipal, Depends(require_roles(*_ADMINS))]

EvaluationLimit = Annotated[None, Depends(enforce_rate_limit(RateLimitScope.evaluation))]
# Comparison reads: they cost a computation, but must not use up the budget that starts runs.
EvaluationReadLimit = Annotated[None, Depends(enforce_rate_limit(RateLimitScope.evaluation_read))]
AdminLimit = Annotated[None, Depends(enforce_rate_limit(RateLimitScope.admin))]
DbSession = Annotated[AsyncSession, Depends(get_db_session)]


def organization_of(principal: AuthenticatedPrincipal) -> UUID:
    try:
        return UUID(str(principal.organization_id))
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="No active organization context for principal",
        ) from exc


def actor_user_of(principal: AuthenticatedPrincipal) -> UUID | None:
    """The acting ``users.id``; ``None`` for a credential that acts for no user."""
    if not credential_acts_for_user(principal):
        return None
    try:
        return UUID(principal.user_id)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="Principal user context is invalid"
        ) from exc


def parse_id(value: str, what: str) -> UUID:
    """A malformed id is the same ``404`` as an unknown one."""
    try:
        return UUID(value)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=f"{what} not found"
        ) from exc


def request_id_of(request: Request) -> str | None:
    value = getattr(request.state, "request_id", None)
    if isinstance(value, str) and value.strip():
        return value
    return request.headers.get("x-request-id")


async def load_run(
    session: AsyncSession, principal: AuthenticatedPrincipal, run_id: str
) -> EvaluationRun:
    run = await _repository.get_evaluation_run_for_organization(
        session,
        evaluation_run_id=parse_id(run_id, "Evaluation run"),
        organization_id=organization_of(principal),
    )
    if run is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Evaluation run not found"
        )
    return run


async def target_progress(
    session: AsyncSession, *, organization_id: UUID, run_id: UUID
) -> list[RunTargetProgress]:
    """Items per comparison target; empty for a run of the single task engine."""
    targets: dict[int, RunTargetProgress] = {}
    rows = await _items.target_counts(session, organization_id=organization_id, run_id=run_id)
    for index, item_status, count in rows:
        entry = targets.setdefault(index, RunTargetProgress(target_index=index))
        entry.items_total += count
        if item_status == ItemStatus.errored.value:
            entry.items_errored += count
        if item_status in (ItemStatus.scored.value, ItemStatus.errored.value):
            entry.items_done += count
    return list(targets.values())


async def retryable_items(session: AsyncSession, *, organization_id: UUID, run_id: UUID) -> int:
    """The server's answer to "is there anything to retry", the same rule ``retry`` uses."""
    return await _items.count_retryable(session, organization_id=organization_id, run_id=run_id)


def run_state_fields(run: EvaluationRun) -> dict[str, object]:
    """The 1.8.0 fields of a run that list and detail share."""
    state = engine_state_of(run)
    return {
        "engine": run_engine_of(run) or "v1",
        "outcome": run.outcome,
        "error_code": run.error_code,
        "triggered_by": run.triggered_by,
        "progress": RunProgress(
            items_total=run.items_total or 0,
            items_done=run.items_done or 0,
            items_errored=run.items_errored or 0,
        ),
        "totals": RunTotals(
            input_tokens=run.total_input_tokens or 0,
            output_tokens=run.total_output_tokens or 0,
            cost_usd=float(run.total_cost_usd or 0),
            cost_limit_enforced=not state.get("unenforced_cost_limit"),
        ),
    }
