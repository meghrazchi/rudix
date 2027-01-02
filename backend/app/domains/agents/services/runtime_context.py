"""Runtime state and budget rules of the agent loop (split from ``runtime.py``, R06-13).

``_RuntimeContext`` is the mutable state of one run: the selected documents, the latest
tool output, and the counters the budgets are checked against. The budget helpers are pure
functions so the inline and worker paths enforce exactly the same limits.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from app.core.config import settings
from app.domains.agents.schemas import (
    AgentBudgetConfig,
    AgentRuntimeMode,
    AgentRuntimeRequest,
)
from app.domains.agents.services.workflows.definitions import WORKFLOWS
from app.domains.agents.services.workflows.plan import WorkflowState

# Steps of a workflow run that may take as long as a model call, with room for the others.
_WORKFLOW_MODEL_TIMEOUTS = 5


@dataclass
class _RuntimeContext:
    mode: AgentRuntimeMode
    question: str
    selected_document_ids: list[str]
    latest_output: dict[str, Any] | None = None
    steps_executed: int = 0
    tool_calls_executed: int = 0
    total_tokens: int = 0
    total_cost_usd: Decimal = Decimal("0")
    blocked_document_instruction_signals: int = 0
    # R13-01 (``tool_loop``): model calls made, invalid tool calls answered with an error,
    # and the budget that ended the run with a partial answer.
    model_calls: int = 0
    invalid_tool_calls: int = 0
    budget_reached: str | None = None
    # R13-07: per-step usage ledger (``usage_ledger``) and how many entries usage events
    # already counted.
    ledger: list[dict[str, Any]] = field(default_factory=list)
    ledger_recorded: int = 0
    # Results the steps of a workflow run hand on (``workflows/plan``).
    workflow: WorkflowState = field(default_factory=WorkflowState)


def _lowest(requested: Any, default: Any) -> Any:
    if requested is None:
        return default
    if default is None:
        return requested
    return min(requested, default)


def resolve_budget(
    requested_budget: AgentBudgetConfig | None,
    *,
    tool_loop: bool = False,
    workflow: bool = False,
) -> AgentBudgetConfig:
    """The run's budget: the request's limits, never above the settings.

    ``tool_loop`` runs (R13-01) also get default token and cost caps
    (``AGENT_RUN_MAX_TOTAL_TOKENS``, ``AGENT_RUN_MAX_COST_USD``); ``plan`` runs keep none
    unless the request sets them, as before. Workflow runs get the same caps, and time for
    their model steps (they always run in the worker).
    """
    capped = tool_loop or workflow
    model_steps = _WORKFLOW_MODEL_TIMEOUTS if workflow else 1
    defaults = AgentBudgetConfig(
        max_steps=settings.agent_max_steps,
        max_runtime_ms=max(
            settings.agent_max_steps * settings.agent_tool_timeout_ms,
            settings.agent_model_tool_timeout_ms * model_steps,
            5_000,
        ),
        max_tool_calls=settings.agent_tool_max_calls_per_run,
        max_total_tokens=settings.agent_run_max_total_tokens if capped else None,
        max_total_cost_usd=settings.agent_run_max_cost_usd if capped else None,
    )
    if requested_budget is None:
        return defaults
    return AgentBudgetConfig(
        max_steps=min(requested_budget.max_steps, defaults.max_steps),
        max_runtime_ms=min(requested_budget.max_runtime_ms, defaults.max_runtime_ms),
        max_tool_calls=min(requested_budget.max_tool_calls, defaults.max_tool_calls),
        max_total_tokens=_lowest(requested_budget.max_total_tokens, defaults.max_total_tokens),
        max_total_cost_usd=_lowest(
            requested_budget.max_total_cost_usd, defaults.max_total_cost_usd
        ),
    )


def budget_payload(budget: AgentBudgetConfig) -> dict[str, Any]:
    """The ``agent_runs.budget`` column value of a resolved budget."""
    return {
        "max_steps": budget.max_steps,
        "max_runtime_ms": budget.max_runtime_ms,
        "max_tool_calls": budget.max_tool_calls,
        "max_total_tokens": budget.max_total_tokens,
        "max_total_cost_usd": str(budget.max_total_cost_usd)
        if budget.max_total_cost_usd is not None
        else None,
    }


def select_mode(request: AgentRuntimeRequest) -> AgentRuntimeMode:
    if request.workflow_type is not None:
        return WORKFLOWS[request.workflow_type].mode
    if request.mode is not AgentRuntimeMode.auto:
        return request.mode
    objective = request.objective.lower()
    if len(request.document_ids) > 1 or "compare" in objective:
        return AgentRuntimeMode.compare
    if "summary" in objective or "summarize" in objective:
        return AgentRuntimeMode.summarize
    return AgentRuntimeMode.answer


def check_budget_before_step(
    *,
    budget: AgentBudgetConfig,
    context: _RuntimeContext,
    elapsed_ms: int,
) -> str | None:
    if context.steps_executed >= budget.max_steps:
        return "Step budget exceeded"
    if context.tool_calls_executed >= budget.max_tool_calls:
        return "Tool-call budget exceeded"
    if elapsed_ms > budget.max_runtime_ms:
        return "Runtime budget exceeded"
    return None


def check_budget_after_step(*, budget: AgentBudgetConfig, context: _RuntimeContext) -> str | None:
    if budget.max_total_tokens is not None and context.total_tokens > budget.max_total_tokens:
        return "Token budget exceeded"
    if budget.max_total_cost_usd is not None and context.total_cost_usd > budget.max_total_cost_usd:
        return "Cost budget exceeded"
    return None


def extract_usage(output: dict[str, Any]) -> dict[str, Any]:
    debug = output.get("debug")
    if not isinstance(debug, dict):
        return {"total_tokens": 0, "total_cost_usd": Decimal("0")}
    usage = debug.get("usage")
    if not isinstance(usage, dict):
        return {"total_tokens": 0, "total_cost_usd": Decimal("0")}
    raw_tokens = usage.get("total_tokens", 0)
    raw_cost = usage.get("total_cost_usd", "0")
    try:
        total_tokens = int(raw_tokens)
    except (TypeError, ValueError):
        total_tokens = 0
    try:
        total_cost_usd = Decimal(str(raw_cost))
    except Exception:
        total_cost_usd = Decimal("0")
    return {
        "total_tokens": max(total_tokens, 0),
        "total_cost_usd": max(total_cost_usd, Decimal("0")),
    }


def safe_int(value: Any) -> int:
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return 0
