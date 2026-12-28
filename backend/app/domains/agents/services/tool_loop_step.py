"""One tool call of a ``tool_loop`` run as a step (R13-01, split out in R13-05).

``run_tool_step`` writes the step row, runs the call through ``AgentToolExecutor`` (org
policy overrides, authorization, budgets, approvals, redaction, audit, safe errors), and ends
the step. A validation error goes back to the model; an approval requirement pauses the run in
``waiting_approval``; any other error fails it. A successful result passes the R13-05 guards
(``tool_loop_guards.admit_tool_output``) before it becomes the ``tool`` message.

Side effects and approvals (R13-05):

- a side-effect tool's call carries the idempotency key ``{run_id}:{sequence}:{tool}``, so a
  resumed run reuses the stored result of a call that already succeeded (``tool_call_reuse``);
  the selector still offers only read-only tools to the model (``tool_selector``), and the MCP
  surface never runs side effects (``tool_argument_guard.ensure_call_context``);
- an approval applies to the call it was requested for only: a model-chosen call never carries
  an approval ID, so a tool that requires approval (its own flag or an organization override)
  pauses the run every time the model calls it. When the approval is granted, the worker
  resumes the run and ``tool_loop_resume`` runs that same call (``PendingCall``, the waiting
  step's tool and arguments) with the approval ID before the next model call.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import UTC, datetime
from time import perf_counter
from typing import TYPE_CHECKING, Any

from app.core.token_profile import token_flag
from app.domains.agents.schemas import (
    AgentRuntimeResult,
    PlannedToolSelection,
    ToolCall,
    ToolEffectPolicy,
    ToolError,
    ToolErrorCode,
)
from app.domains.agents.services.run_stream import STEP_COMPLETED, STEP_STARTED
from app.domains.agents.services.runtime_steps import (
    _finish_step,
    _start_step,
    side_effect_idempotency_key,
)
from app.domains.agents.services.tool_loop_context import model_view
from app.domains.agents.services.tool_loop_guards import admit_tool_output, call_key
from app.domains.agents.services.usage_ledger import record_tool_result
from app.models.enums import AgentRunStatus, AgentStepStatus

if TYPE_CHECKING:
    from app.domains.agents.services.runtime import AgentRuntime
    from app.domains.agents.services.tool_loop import ToolLoopContext


@dataclass(frozen=True)
class PendingCall:
    """A call that waited for an approval which was granted; a resumed run runs it first."""

    sequence: int
    tool_name: str
    approval_id: str
    arguments: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class StepOutcome:
    """``content`` for the model, a retryable ``error``, or the ``result`` that ends the run."""

    content: str = ""
    error: ToolError | None = None
    result: AgentRuntimeResult | None = None


def _tool_call(
    rt: AgentRuntime,
    ctx: ToolLoopContext,
    *,
    name: str,
    arguments: dict[str, Any],
    sequence: int,
    approval_id: str | None,
) -> ToolCall:
    loop = ctx.loop
    spec = rt._registry.get_spec(name)
    idempotency_key = None
    if spec is not None and spec.effect_policy is ToolEffectPolicy.side_effect:
        idempotency_key = side_effect_idempotency_key(loop.run_id, sequence, name)
    return ToolCall(
        run_id=str(loop.run_id),
        tool_name=name,
        organization_id=str(loop.organization_id),
        user_id=str(loop.user_id),
        arguments=arguments,
        idempotency_key=idempotency_key,
        approval_id=approval_id,
    )


async def run_tool_step(
    rt: AgentRuntime,
    ctx: ToolLoopContext,
    *,
    name: str,
    arguments: dict[str, Any],
    sequence: int,
    approval_id: str | None = None,
) -> StepOutcome:
    loop = ctx.loop
    selection = PlannedToolSelection(
        step_name=f"tool_loop_{sequence}_{name}"[:120], tool_name=name, arguments=arguments
    )
    step_started_perf = perf_counter()
    step = await _start_step(rt, loop, sequence, selection, arguments)
    await loop.emit_step(STEP_STARTED, sequence, selection, status="running")
    await loop.save()
    tool_result = await rt._executor.execute(
        session=loop.session,
        call=_tool_call(
            rt, ctx, name=name, arguments=arguments, sequence=sequence, approval_id=approval_id
        ),
        principal=loop.principal,
        request_id=loop.request_id,
    )
    loop.context.tool_calls_executed += 1
    await loop.save()
    error = tool_result.error
    if error is not None and error.code is ToolErrorCode.validation_failed:
        record_tool_result(loop.context, sequence=sequence, tool_name=name, result=tool_result)
        await rt._repository.update_agent_step(
            loop.session,
            agent_step_id=step.id,
            organization_id=loop.organization_id,
            status=AgentStepStatus.failed.value,
            outputs={},
            metrics={"latency_ms": tool_result.latency_ms or 0},
            error_message=error.safe_message,
            error_details=error.model_dump(),
            completed_at=datetime.now(tz=UTC),
            duration_ms=int((perf_counter() - step_started_perf) * 1000),
        )
        await loop.emit_step(STEP_COMPLETED, sequence, selection, status="failed")
        await loop.save()
        return StepOutcome(error=error)
    result = await _finish_step(rt, loop, step, sequence, selection, tool_result, step_started_perf)
    if result is None or result.status != AgentRunStatus.waiting_approval.value:
        status = "completed" if result is None else "failed"
        await loop.emit_step(STEP_COMPLETED, sequence, selection, status=status)
    await loop.save()
    if result is not None:
        return StepOutcome(result=result)
    output = await admit_tool_output(
        rt, loop, tool_name=name, sequence=sequence, output=tool_result.output or {}
    )
    ctx.record_grounded(name, output)
    # Evidence above comes from the whole output; the model may get the lean view of it.
    shown = model_view(output) if token_flag("agent_lean_tool_results_enabled") else output
    content = json.dumps(shown, ensure_ascii=False, default=str)
    # R13-06: only a read-only tool's result is memoized for the run; a side-effect call
    # is never answered from memory (its idempotency key guards a retry instead).
    spec = rt._registry.get_spec(name)
    if spec is not None and spec.effect_policy is ToolEffectPolicy.read_only:
        ctx.repeated.remember(call_key(name, arguments), content)
    return StepOutcome(content=content)
