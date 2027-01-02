"""Evaluation adapter of the agent runtime (1.3.0, R13-08).

The evaluation worker runs each agent task through ``AgentRuntime.execute``, the loop users
get: tool selection, the model's tool calls, the executor's authorization, budgets,
redaction, guards, audit, grounded final answer, and the usage ledger all apply. The
differences from a workspace run:

- side-effect tools are stubbed: their specifications stay (so selection, authorization,
  approval, and idempotency rules are measured as they are), but the handler returns a
  marker result and changes nothing;
- external MCP servers are not contacted (the evaluation measures the platform's tools);
- the run is stored like any agent run of the principal (its steps, ledger, and audit
  events are the evaluation's evidence); the evaluation result stores its run ID;
- a run that pauses for approval (an organization policy can require approval even for a
  read-only tool) is cancelled with its pending approvals, so the evaluation leaves nothing
  in the approval queue that could resume it outside this transport; the task is scored
  with the observed ``waiting_approval`` status.

Authorization is not relaxed: the principal's roles, document access, organization tool
policy, and organization scoping apply exactly as on ``POST /agent/runs``. The evaluation
worker refuses agent-task runs while ``FEATURE_ENABLE_AGENTS`` is off. Unlike
``POST /agent/runs``, these runs do not check or consume the organization's ``agent_runs``
quota: the evaluation rate limit and quota bound them.
"""

from __future__ import annotations

from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from datetime import UTC, datetime
from time import perf_counter
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.models import AuthenticatedPrincipal
from app.db.tenant_context import bind_session_tenant
from app.domains.agents.repositories import AgentRunRepository, AgentRunWorkerRepository
from app.domains.agents.schemas import (
    AgentRuntimeRequest,
    AgentRuntimeResult,
    ToolCall,
    ToolEffectPolicy,
)
from app.domains.agents.services.document_intelligence_tools import (
    register_document_intelligence_handlers,
)
from app.domains.agents.services.document_navigation_tools import (
    register_document_navigation_handlers,
)
from app.domains.agents.services.document_relation_tools import (
    register_document_relation_handlers,
)
from app.domains.agents.services.external_mcp import ExternalMCPToolManager
from app.domains.agents.services.runtime import AgentRuntime
from app.domains.agents.services.tool_loop import ProviderFactory
from app.domains.agents.services.tool_registry import (
    ToolHandler,
    ToolRegistry,
    build_default_tool_specs,
)
from app.domains.agents.services.usage_ledger import KIND_MODEL, KIND_TOOL, totals
from app.domains.agents.services.workflows.tools import register_workflow_handlers
from app.domains.evaluations.services.agent_task_metrics import AgentTaskObservation
from app.models.agent import AgentRun, AgentStep
from app.models.enums import AgentRunStatus

EVALUATION_STUB_KEY = "evaluation_stub"
TOOL_LOOP_ENGINE = "tool_loop"
PLAN_ENGINE = "plan"

SessionFactory = Callable[[], AbstractAsyncContextManager[AsyncSession]]


def _stub_handler(tool_name: str) -> ToolHandler:
    async def handler(call: ToolCall, principal: AuthenticatedPrincipal) -> dict[str, Any]:
        del call, principal
        return {
            EVALUATION_STUB_KEY: True,
            "tool_name": tool_name,
            "message": "Side effect not performed during evaluation.",
        }

    return handler


def default_registry() -> ToolRegistry:
    """The production tool registry (what ``AgentRuntime()`` builds)."""
    registry = ToolRegistry(specs=build_default_tool_specs())
    register_document_intelligence_handlers(registry=registry)
    register_document_navigation_handlers(registry=registry)
    register_document_relation_handlers(registry=registry)
    register_workflow_handlers(registry=registry)
    return registry


def evaluation_registry(source: ToolRegistry | None = None) -> ToolRegistry:
    """``source`` (default: the production registry) with side-effect handlers stubbed."""
    base = source if source is not None else default_registry()
    registry = ToolRegistry()
    for spec in base.list_specs():
        if spec.effect_policy is ToolEffectPolicy.side_effect:
            registry.register_tool(spec=spec, handler=_stub_handler(spec.name))
            continue
        handler = base.get_handler(spec.name)
        if handler is None:
            registry.register_spec(spec)
        else:
            registry.register_tool(spec=spec, handler=handler)
    return registry


def evaluation_runtime(
    *,
    registry: ToolRegistry | None = None,
    provider_factory: ProviderFactory | None = None,
) -> AgentRuntime:
    """An ``AgentRuntime`` with stubbed side effects and no external MCP servers."""
    return AgentRuntime(
        registry=evaluation_registry(registry),
        external_mcp_tool_manager=ExternalMCPToolManager(
            external_servers=(), feature_enabled=False
        ),
        tool_loop_provider_factory=provider_factory,
    )


def _citations(result: AgentRuntimeResult) -> tuple[tuple[str, str | None], ...]:
    if result.outcome is None:
        return ()
    cited: list[tuple[str, str | None]] = []
    for citation in result.outcome.citations:
        document_id = citation.get("document_id")
        if document_id is None:
            continue
        chunk_id = citation.get("chunk_id")
        cited.append((str(document_id), str(chunk_id) if chunk_id is not None else None))
    return tuple(cited)


def observe(
    result: AgentRuntimeResult,
    run: AgentRun | None,
    *,
    runtime_engine: str = PLAN_ENGINE,
    latency_ms: int,
) -> AgentTaskObservation:
    """The observation of a finished run: its result plus its stored usage ledger."""
    stored = (run.usage_ledger_json if run is not None else None) or {}
    raw_entries = stored.get("entries") if isinstance(stored, dict) else None
    entries = [entry for entry in raw_entries or [] if isinstance(entry, dict)]
    model_calls = sum(1 for entry in entries if entry.get("kind") == KIND_MODEL)
    ledger = totals(entries)
    outcome = result.outcome
    return AgentTaskObservation(
        status=result.status,
        tools_called=tuple(
            str(entry.get("name")) for entry in entries if entry.get("kind") == KIND_TOOL
        ),
        steps=model_calls if runtime_engine == TOOL_LOOP_ENGINE else result.steps_executed,
        total_tokens=result.total_tokens,
        input_tokens=ledger.input_tokens,
        output_tokens=ledger.output_tokens,
        cached_tokens=ledger.cached_tokens,
        cost_usd=float(result.total_cost_usd),
        answer=outcome.answer if outcome is not None else "",
        not_found=outcome.not_found if outcome is not None else False,
        citations=_citations(result),
        runtime_engine=runtime_engine,
        budget_reached=outcome.budget_reached if outcome is not None else None,
        error_code=result.error.code if result.error is not None else None,
        latency_ms=latency_ms,
        run_id=result.run_id,
    )


def _runtime_engine(steps: list[AgentStep]) -> str:
    """The engine the planning step (sequence 0) recorded; ``plan`` when it names none."""
    for step in steps:
        if step.sequence == 0 and (step.outputs_json or {}).get("runtime_engine") == (
            TOOL_LOOP_ENGINE
        ):
            return TOOL_LOOP_ENGINE
    return PLAN_ENGINE


async def _cancel_paused_run(session: AsyncSession, *, run_id: UUID, organization_id: UUID) -> None:
    """Cancel a run paused for approval and its undecided approvals."""
    worker = AgentRunWorkerRepository()
    now = datetime.now(tz=UTC)
    await worker.cancel_pending_approvals(
        session, run_id=run_id, organization_id=organization_id, now=now
    )
    await worker.cancel_active(session, run_id=run_id, organization_id=organization_id, now=now)


async def run_agent_task(
    *,
    runtime: AgentRuntime,
    session_factory: SessionFactory,
    principal: AuthenticatedPrincipal,
    request: AgentRuntimeRequest,
    organization_id: UUID,
    request_id: str | None,
) -> AgentTaskObservation:
    """Run one agent task to its end in its own session and observe it."""
    started = perf_counter()
    async with session_factory() as session:
        bind_session_tenant(session, organization_id)
        result = await runtime.execute(
            session=session, principal=principal, request=request, request_id=request_id
        )
        repository = AgentRunRepository()
        run_id = UUID(result.run_id)
        if result.status == AgentRunStatus.waiting_approval.value:
            await _cancel_paused_run(session, run_id=run_id, organization_id=organization_id)
        run = await repository.get_agent_run(
            session, agent_run_id=run_id, organization_id=organization_id
        )
        steps = await repository.list_agent_steps(
            session, agent_run_id=run_id, organization_id=organization_id
        )
        await session.commit()
    return observe(
        result,
        run,
        runtime_engine=_runtime_engine(steps),
        latency_ms=int((perf_counter() - started) * 1000),
    )
