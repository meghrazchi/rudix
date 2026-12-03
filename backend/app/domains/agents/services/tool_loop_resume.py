"""Worker resume of a ``tool_loop`` run (R13-01).

The conversation of a ``tool_loop`` run is never stored (it holds document text), so a
worker that resumes one starts a new conversation after the steps already taken:

- the engine setup (tools, provider, model) is read from the planning step;
- completed steps restore the counters, the last grounded output, and the retrieved chunk
  IDs of the final answer (R13-04, from the stored outputs); the token and cost
  totals are the larger of the run's running totals (``agent_runs.costs``, written after
  every model call, so calls whose steps never completed still count) and the completed
  steps' cumulative metrics; every model call is assumed to have run at least one tool, so the step
  budget counts the executed tool calls (never fewer model calls than were made);
- a step a previous task left running or waiting is marked failed (``interrupted``) and the
  loop continues after the highest sequence, so no step row is written twice;
- R13-05: a step waiting for an approval that was granted (its tool is in the request's
  ``approval_ids``) is not interrupted: its call (tool and stored arguments) runs again on the
  same step row with that approval ID before the first model call (``PendingCall``);
- earlier tasks' step durations count towards the runtime budget.

The model is offered read-only tools only, so calling one again after a resume is safe; a
side-effect call carries a per-step idempotency key (``tool_loop_step``).
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from time import perf_counter
from typing import TYPE_CHECKING, Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.models import AuthenticatedPrincipal
from app.core.config import settings
from app.domains.agents.schemas import (
    AgentRuntimeEngine,
    AgentRuntimeMode,
    AgentRuntimeRequest,
    AgentRuntimeResult,
)
from app.domains.agents.services.run_stream import RunEventSink
from app.domains.agents.services.runtime_context import _RuntimeContext, select_mode
from app.domains.agents.services.runtime_steps import StepLoop
from app.domains.agents.services.tool_loop import (
    GROUNDED_TOOLS,
    AgentToolLoop,
    ToolLoopContext,
)
from app.domains.agents.services.tool_loop_budget import loop_step_budget
from app.domains.agents.services.tool_loop_evidence import RunEvidence
from app.domains.agents.services.tool_loop_setup import EngineSetup
from app.domains.agents.services.tool_loop_step import PendingCall
from app.domains.agents.services.tool_result_guard import scan_tool_output
from app.domains.agents.services.usage_ledger import restore as restore_ledger
from app.models.agent import AgentRun, AgentStep
from app.models.enums import AgentStepStatus

if TYPE_CHECKING:
    from app.domains.agents.services.runtime import AgentRuntime

_INTERRUPTED = "Step interrupted by a worker restart"
_OPEN_STATUSES = frozenset(
    {
        AgentStepStatus.queued.value,
        AgentStepStatus.running.value,
        AgentStepStatus.waiting_approval.value,
    }
)


def is_tool_loop_planning(planning: AgentStep) -> bool:
    outputs = planning.outputs_json or {}
    return outputs.get("runtime_engine") == AgentRuntimeEngine.tool_loop.value


def _decimal(value: Any) -> Decimal:
    try:
        return max(Decimal(str(value)), Decimal("0"))
    except (InvalidOperation, ValueError):
        return Decimal("0")


def _non_negative_int(value: Any) -> int:
    try:
        return max(int(value or 0), 0)
    except (TypeError, ValueError):
        return 0


def _mode(run: AgentRun, request: AgentRuntimeRequest) -> AgentRuntimeMode:
    try:
        return AgentRuntimeMode(str((run.observations_json or {}).get("mode")))
    except ValueError:
        return select_mode(request)


def restore_tool_loop_state(
    *,
    run: AgentRun,
    request: AgentRuntimeRequest,
    planning: AgentStep,
    steps: list[AgentStep],
) -> tuple[_RuntimeContext, str | None, dict[str, Any] | None, int]:
    """Context, last grounded tool and output, and the next sequence after ``steps``."""
    selected = (planning.observation_json or {}).get("selected_document_ids")
    context = _RuntimeContext(
        mode=_mode(run, request),
        question=request.question or request.objective,
        selected_document_ids=[str(item) for item in selected]
        if isinstance(selected, list)
        else list(request.document_ids),
    )
    restore_ledger(context, run.usage_ledger_json)
    stored = run.costs_json or {}
    context.total_tokens = _non_negative_int(stored.get("total_tokens"))
    context.total_cost_usd = _decimal(stored.get("total_cost_usd", "0"))
    grounded_tool: str | None = None
    grounded_output: dict[str, Any] | None = None
    next_sequence = 1
    for step in steps:
        next_sequence = max(next_sequence, step.sequence + 1)
        context.tool_calls_executed += 1
        if step.status != AgentStepStatus.completed.value:
            continue
        context.steps_executed += 1
        metrics = step.metrics_json or {}
        context.total_tokens = max(
            context.total_tokens, _non_negative_int(metrics.get("total_tokens"))
        )
        context.total_cost_usd = max(
            context.total_cost_usd, _decimal(metrics.get("total_cost_usd", "0"))
        )
        tool_name = (step.inputs_json or {}).get("tool_name")
        if tool_name in GROUNDED_TOOLS:
            grounded_tool = str(tool_name)
            grounded_output = dict(step.outputs_json or {})
    context.model_calls = context.tool_calls_executed
    return context, grounded_tool, grounded_output, next_sequence


def approved_pending_call(
    steps: list[AgentStep], request: AgentRuntimeRequest
) -> tuple[AgentStep | None, PendingCall | None]:
    """The last step waiting for an approval the request now carries, and its call."""
    for step in reversed(steps):
        if step.status != AgentStepStatus.waiting_approval.value:
            continue
        inputs = step.inputs_json or {}
        tool_name = inputs.get("tool_name")
        approval_id = request.approval_ids.get(str(tool_name))
        arguments = inputs.get("arguments")
        if not isinstance(tool_name, str) or approval_id is None:
            return None, None
        return step, PendingCall(
            sequence=step.sequence,
            tool_name=tool_name,
            approval_id=approval_id,
            arguments=dict(arguments) if isinstance(arguments, dict) else {},
        )
    return None, None


def restore_evidence(steps: list[AgentStep]) -> RunEvidence:
    """The chunks the completed steps retrieved, in step order (R13-04). Stored outputs are
    the tools' own results, so the context-injection scan runs again (R13-05)."""
    evidence = RunEvidence()
    for step in sorted(steps, key=lambda item: item.sequence):
        if step.status == AgentStepStatus.completed.value:
            tool_name = (step.inputs_json or {}).get("tool_name")
            output = dict(step.outputs_json or {})
            if settings.agent_document_instruction_guard_enabled:
                output = scan_tool_output(output).output
            evidence.record(str(tool_name), output)
    return evidence


async def resume_tool_loop(
    rt: AgentRuntime,
    *,
    session: AsyncSession,
    principal: AuthenticatedPrincipal,
    run: AgentRun,
    request: AgentRuntimeRequest,
    planning: AgentStep,
    steps: list[AgentStep],
    request_id: str | None,
    events: RunEventSink,
    checkpoint: Callable[[], Awaitable[None]],
) -> AgentRuntimeResult:
    later = sorted((step for step in steps if step.sequence >= 1), key=lambda s: s.sequence)
    pending_step, pending = approved_pending_call(later, request)
    for step in later:
        if step is pending_step:
            continue
        if step.status in _OPEN_STATUSES:
            await rt._repository.update_agent_step(
                session,
                agent_step_id=step.id,
                organization_id=run.organization_id,
                status=AgentStepStatus.failed.value,
                error_message=_INTERRUPTED,
                error_details={"code": "interrupted"},
                completed_at=datetime.now(tz=UTC),
            )
    taken = [step for step in later if step is not pending_step]
    context, grounded_tool, grounded_output, next_sequence = restore_tool_loop_state(
        run=run, request=request, planning=planning, steps=taken
    )
    if pending is not None:
        next_sequence = max(next_sequence, pending.sequence + 1)
    budget = rt._resolve_budget(request.budget, tool_loop=True)
    loop = StepLoop(
        session=session,
        principal=principal,
        run_id=run.id,
        organization_id=run.organization_id,
        user_id=rt._user_uuid(principal),
        request=request,
        plan=[],
        budget=loop_step_budget(budget),
        context=context,
        request_id=request_id,
        started_perf=perf_counter(),
        events=events,
        checkpoint=checkpoint,
        existing_steps={pending_step.sequence: pending_step} if pending_step is not None else {},
        base_elapsed_ms=sum(int(step.duration_ms or 0) for step in [planning, *later]),
    )
    return await AgentToolLoop(rt, provider_factory=rt._tool_loop_provider_factory).run(
        ToolLoopContext(
            loop=loop,
            setup=EngineSetup.from_planning_outputs(dict(planning.outputs_json or {})),
            budget=budget,
            next_sequence=next_sequence,
            grounded_tool=grounded_tool,
            grounded_output=grounded_output,
            evidence=restore_evidence(taken),
            pending=pending,
        )
    )
