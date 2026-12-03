"""Budget checks of the ``tool_loop`` engine (R13-01).

Before every model call the loop compares the run's counters with its budget: steps (model
calls, ``AGENT_MAX_STEPS``), runtime, and the estimated tokens and cost of the next call
against the run's caps (``AGENT_RUN_MAX_TOTAL_TOKENS``, ``AGENT_RUN_MAX_COST_USD``). The
estimate is deliberately simple (characters per token) and errs towards stopping early.

The run's final grounded generation (R13-04) is checked the same way before it starts: its
prompt is estimated as the question plus ``CHUNK_SIZE_TOKENS`` per evidence chunk. When it
would break the token or cost cap, the run ends as a budget stop instead (the last grounded
tool answer, verified, or a not-found answer), so no new generation starts past them.
"""

from __future__ import annotations

import json

from app.core.config import settings
from app.domains.agents.schemas import AgentBudgetConfig
from app.domains.agents.services.runtime_context import _RuntimeContext
from app.domains.agents.services.tool_loop_evidence import RunEvidence
from app.domains.agents.services.tool_loop_setup import SYSTEM_RULES, EngineSetup
from app.domains.ai.providers.protocols import ChatMessage, ProviderToolSpec
from app.domains.chat.services.aux_llm import estimate_llm_cost

# Completion tokens assumed for the next call when the profile sets no ``max_tokens``.
DEFAULT_COMPLETION_ESTIMATE = 1024
# Characters per token for the pre-call estimate (the same rule as stream usage estimates).
CHARS_PER_TOKEN = 4

BUDGET_MESSAGES: dict[str, str] = {
    "steps": "Step budget exceeded",
    "tool_calls": "Tool-call budget exceeded",
    "runtime": "Runtime budget exceeded",
    "tokens": "Token budget exceeded",
    "cost": "Cost budget exceeded",
    # R13-05: identical tool calls repeated too often (``tool_loop_guards``).
    "repeated_calls": "Repeated tool call limit reached",
}


def estimate_prompt_tokens(
    messages: list[ChatMessage], tools: list[ProviderToolSpec], system: str = SYSTEM_RULES
) -> int:
    characters = len(system)
    for tool in tools:
        characters += len(tool.name) + len(tool.description)
        characters += len(json.dumps(tool.parameters, default=str))
    for message in messages:
        characters += len(message.text)
        for call in message.tool_calls:
            characters += len(call.name) + len(call.arguments)
    return characters // CHARS_PER_TOKEN + 1


def exhausted_budget(
    *,
    budget: AgentBudgetConfig,
    context: _RuntimeContext,
    elapsed_ms: int,
    setup: EngineSetup,
    messages: list[ChatMessage],
    tools: list[ProviderToolSpec],
) -> str | None:
    """The budget the next model call would break, compared before the call."""
    if context.model_calls >= budget.max_steps:
        return "steps"
    if elapsed_ms > budget.max_runtime_ms:
        return "runtime"
    return _over_caps(
        budget=budget,
        context=context,
        setup=setup,
        prompt_estimate=estimate_prompt_tokens(messages, tools),
    )


def final_generation_budget(
    *,
    budget: AgentBudgetConfig,
    context: _RuntimeContext,
    setup: EngineSetup,
    evidence: RunEvidence,
) -> str | None:
    """The token or cost cap the run's new final generation would break, compared before
    the generation; ``None`` when it fits or the final answer is no new generation."""
    if not evidence.needs_generation(budget_reached=context.budget_reached is not None):
        return None
    chunk_count = min(len(evidence.chunks), settings.agent_final_answer_max_chunks)
    prompt_estimate = (
        len(context.question) // CHARS_PER_TOKEN + 1 + chunk_count * settings.chunk_size_tokens
    )
    return _over_caps(budget=budget, context=context, setup=setup, prompt_estimate=prompt_estimate)


def _over_caps(
    *,
    budget: AgentBudgetConfig,
    context: _RuntimeContext,
    setup: EngineSetup,
    prompt_estimate: int,
) -> str | None:
    completion_estimate = setup.max_tokens or DEFAULT_COMPLETION_ESTIMATE
    if budget.max_total_tokens is not None and (
        context.total_tokens + prompt_estimate + completion_estimate > budget.max_total_tokens
    ):
        return "tokens"
    if budget.max_total_cost_usd is not None:
        estimate = estimate_llm_cost(
            prompt_estimate,
            completion_estimate,
            provider_key=setup.provider_key,
            model_name=setup.model,
        )
        if context.total_cost_usd + estimate > budget.max_total_cost_usd:
            return "cost"
    return None


def loop_step_budget(budget: AgentBudgetConfig) -> AgentBudgetConfig:
    """The step loop's copy of the budget: token and cost caps are checked before each
    model call by the tool loop, not after each step."""
    return budget.model_copy(update={"max_total_tokens": None, "max_total_cost_usd": None})
