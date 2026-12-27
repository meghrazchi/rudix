"""Who may see an agent run: one rule for every surface that reads or changes a run.

A person sees the runs they started; owners and admins see every run of their organization.
Any other run answers like a missing one (404). A shared trace link is a separate, explicit
grant: whoever may see a run can create one, and the link itself is always redacted.
"""

from __future__ import annotations

from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.models import AuthenticatedPrincipal
from app.domains.agents.repositories import AgentRunRepository
from app.models.agent import AgentRun
from app.models.enums import OrganizationRole

ALL_RUNS_ROLES = frozenset({OrganizationRole.owner.value, OrganizationRole.admin.value})

_runs = AgentRunRepository()


def may_see_run(run: AgentRun, principal: AuthenticatedPrincipal) -> bool:
    """Own runs, or all for owner and admin; ``run`` was read in the principal's organization."""
    if not ALL_RUNS_ROLES.isdisjoint(role.strip().lower() for role in principal.roles):
        return True
    return run.user_id == UUID(principal.user_id)


async def visible_run_or_404(
    session: AsyncSession,
    *,
    run_id: UUID,
    organization_id: UUID,
    principal: AuthenticatedPrincipal,
) -> AgentRun:
    run = await _runs.get_agent_run(session, agent_run_id=run_id, organization_id=organization_id)
    if run is None or not may_see_run(run, principal):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Agent run not found")
    return run
