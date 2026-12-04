"""A step that needs an approval pauses its run (split from ``runtime_steps.py``, R13-07).

The step becomes ``waiting_approval``, the run too, and a usage event with the ledger so far
is written; the run resumes in a worker once the approval is decided.
"""

from __future__ import annotations

from datetime import UTC, datetime
from time import perf_counter
from typing import TYPE_CHECKING
from uuid import UUID

from app.core.logging import log_agent_event
from app.domains.agents.schemas import (
    AgentRuntimeError,
    AgentRuntimeResult,
    PlannedToolSelection,
    ToolResult,
)
from app.domains.agents.services.usage_ledger import record_tool_result
from app.models.enums import AgentRunStatus, AgentStepStatus

if TYPE_CHECKING:
    from app.domains.agents.services.runtime import AgentRuntime
    from app.domains.agents.services.runtime_steps import StepLoop


async def _wait_for_approval(
    rt: AgentRuntime,
    loop: StepLoop,
    *,
    step_id: UUID,
    sequence: int,
    selection: PlannedToolSelection,
    tool_result: ToolResult,
    step_started_perf: float,
) -> AgentRuntimeResult:
    error = tool_result.error
    assert error is not None
    context = loop.context
    record_tool_result(
        context, sequence=sequence, tool_name=selection.tool_name, result=tool_result
    )
    pending_approval_id = error.details.get("approval_id")
    await rt._repository.update_agent_step(
        loop.session,
        agent_step_id=step_id,
        organization_id=loop.organization_id,
        status=AgentStepStatus.waiting_approval.value,
        outputs={},
        metrics={"latency_ms": tool_result.latency_ms or 0},
        error_message=error.safe_message,
        error_details=error.model_dump(),
        completed_at=datetime.now(tz=UTC),
        duration_ms=int((perf_counter() - step_started_perf) * 1000),
    )
    await rt._repository.update_agent_run(
        loop.session,
        agent_run_id=loop.run_id,
        organization_id=loop.organization_id,
        status=AgentRunStatus.waiting_approval.value,
        observations={
            "pending_approval_id": pending_approval_id,
            "pending_tool_name": selection.tool_name,
            "steps_executed": context.steps_executed,
            "tool_calls_executed": context.tool_calls_executed,
        },
    )
    log_agent_event(
        event="agent.runtime.waiting_approval",
        organization_id=str(loop.organization_id),
        user_id=str(loop.user_id),
        run_id=str(loop.run_id),
        pending_approval_id=pending_approval_id,
        pending_tool_name=selection.tool_name,
        steps_executed=context.steps_executed,
        tool_calls_executed=context.tool_calls_executed,
    )
    await rt._record_runtime_usage_event(
        session=loop.session,
        organization_id=loop.organization_id,
        user_id=loop.user_id,
        run_id=loop.run_id,
        request_id=loop.request_id,
        context=context,
        status=AgentRunStatus.waiting_approval.value,
        confidence=None,
        not_found=None,
        error_code="approval_required",
        runtime_ms=loop.elapsed_ms(),
    )
    return AgentRuntimeResult(
        run_id=str(loop.run_id),
        status=AgentRunStatus.waiting_approval.value,
        steps_executed=context.steps_executed,
        tool_calls_executed=context.tool_calls_executed,
        total_tokens=context.total_tokens,
        total_cost_usd=context.total_cost_usd,
        outcome=None,
        error=AgentRuntimeError(
            code=error.code.value,
            message=error.safe_message,
            retryable=False,
            request_id=loop.request_id,
            details=error.details,
        ),
    )
