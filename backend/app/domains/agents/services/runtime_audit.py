"""Audit entries of an agent run's lifecycle (split from ``runtime_outcome.py``, R13-07).

Started, completed, and failed runs write one ``agent.runtime.*`` audit row each. Metadata
holds counts, codes, and a short objective preview; the functions take the ``AgentRuntime``
so its audit service (and test substitutions on the instance) is used.
"""

from __future__ import annotations

from typing import TYPE_CHECKING
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.models import AuthenticatedPrincipal
from app.domains.agents.schemas import AgentRuntimeOutcome
from app.domains.agents.services.runtime_context import _RuntimeContext

if TYPE_CHECKING:
    from app.domains.agents.services.runtime import AgentRuntime


async def audit_started(
    rt: AgentRuntime,
    *,
    session: AsyncSession,
    principal: AuthenticatedPrincipal,
    run_id: UUID,
    request_id: str | None,
    mode: str,
    objective: str,
) -> None:
    await rt._audit_service.record(
        session,
        organization_id=rt._organization_uuid(principal),
        user_id=rt._user_uuid(principal),
        action="agent.runtime.started",
        resource_type="agent_run",
        resource_id=run_id,
        request_id=request_id,
        metadata={"mode": mode, "objective_preview": objective[:120]},
    )


async def audit_completed(
    rt: AgentRuntime,
    *,
    session: AsyncSession,
    principal: AuthenticatedPrincipal,
    run_id: UUID,
    request_id: str | None,
    context: _RuntimeContext,
    outcome: AgentRuntimeOutcome,
) -> None:
    await rt._audit_service.record(
        session,
        organization_id=rt._organization_uuid(principal),
        user_id=rt._user_uuid(principal),
        action="agent.runtime.completed",
        resource_type="agent_run",
        resource_id=run_id,
        request_id=request_id,
        metadata={
            "mode": context.mode.value,
            "steps_executed": context.steps_executed,
            "tool_calls_executed": context.tool_calls_executed,
            "not_found": outcome.not_found,
            "total_tokens": context.total_tokens,
            "total_cost_usd": str(context.total_cost_usd),
            "blocked_document_instruction_signals": context.blocked_document_instruction_signals,
        },
    )


async def audit_failed(
    rt: AgentRuntime,
    *,
    session: AsyncSession,
    organization_id: UUID,
    run_id: UUID,
    request_id: str | None,
    code: str,
    message: str,
) -> None:
    await rt._audit_service.record(
        session,
        organization_id=organization_id,
        user_id=None,
        action="agent.runtime.failed",
        resource_type="agent_run",
        resource_id=run_id,
        request_id=request_id,
        metadata={"code": code, "message": message},
    )
