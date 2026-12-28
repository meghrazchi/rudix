"""The end of a ``tool_loop`` run: its grounded final answer and the completed run (R13-04).

The final answer (``ToolLoopFinalAnswer``) is bounded by the run's budgets:

- tokens and cost: a new final generation that would break a cap is never started; the run
  becomes a budget stop (``final_generation_budget``), so its last grounded tool answer is
  verified, or the answer is not found with reason ``budget_reached``;
- runtime: the final answer runs under the runtime budget left, and at least
  ``AGENT_TOOL_TIMEOUT_MS`` (so a run stopped by its runtime budget can still verify its
  last grounded answer). A final answer that outlives that bound fails the run with
  ``budget_exceeded`` and ``details.budget`` ``runtime``, like a model call that outlives
  the runtime budget.

Any other error fails the run with ``final_answer_failed`` and no details.
"""

from __future__ import annotations

import asyncio
from time import perf_counter
from typing import TYPE_CHECKING

from app.core.config import settings
from app.core.logging import log_agent_event
from app.domains.agents.schemas import AgentRuntimeResult
from app.domains.agents.services.runtime_steps import _fail
from app.domains.agents.services.tool_loop_answer import FinalAnswer
from app.domains.agents.services.tool_loop_budget import BUDGET_MESSAGES, final_generation_budget
from app.domains.agents.services.usage_ledger import record_final_answer

if TYPE_CHECKING:
    from app.domains.agents.services.runtime import AgentRuntime
    from app.domains.agents.services.tool_loop import ToolLoopContext


class _FinalAnswerTimeout(Exception):
    """The final answer outlived the runtime it was given."""


def final_answer_timeout_ms(ctx: ToolLoopContext) -> int:
    """The runtime budget left, and at least ``AGENT_TOOL_TIMEOUT_MS``."""
    remaining_ms = max(0, ctx.budget.max_runtime_ms - ctx.loop.elapsed_ms())
    return max(remaining_ms, settings.agent_tool_timeout_ms)


async def _build(rt: AgentRuntime, ctx: ToolLoopContext) -> FinalAnswer:
    loop = ctx.loop
    context = loop.context
    deadline = asyncio.timeout(final_answer_timeout_ms(ctx) / 1000)
    try:
        async with deadline:
            # A savepoint: a database error in the final answer's reads leaves the session
            # usable, so the safe failure record is still written.
            async with loop.session.begin_nested():
                return await rt._tool_loop_final_answer.build(
                    session=loop.session,
                    principal=loop.principal,
                    organization_id=loop.organization_id,
                    question=context.question,
                    mode=context.mode,
                    evidence=ctx.evidence,
                    budget_reached=context.budget_reached is not None,
                )
    except TimeoutError as exc:
        if deadline.expired():
            raise _FinalAnswerTimeout from exc
        raise


async def complete_run(rt: AgentRuntime, ctx: ToolLoopContext) -> AgentRuntimeResult:
    """Build the run's grounded final answer and complete the run (or fail it safely)."""
    loop = ctx.loop
    context = loop.context
    # A new final generation that would break the token or cost cap makes the run a
    # budget stop: its last grounded answer is verified, or it is not found.
    context.budget_reached = context.budget_reached or final_generation_budget(
        budget=ctx.budget, context=context, setup=ctx.setup, evidence=ctx.evidence
    )
    final_started = perf_counter()
    try:
        final = await _build(rt, ctx)
    except _FinalAnswerTimeout:
        log_agent_event(
            event="agent.tool_loop.final_answer_timeout",
            organization_id=str(loop.organization_id),
            user_id=str(loop.user_id),
            run_id=str(loop.run_id),
        )
        return await _fail(
            rt,
            loop,
            code="budget_exceeded",
            message=BUDGET_MESSAGES["runtime"],
            details={"budget": "runtime"},
        )
    except Exception as exc:
        log_agent_event(
            event="agent.tool_loop.final_answer_failed",
            organization_id=str(loop.organization_id),
            user_id=str(loop.user_id),
            run_id=str(loop.run_id),
            error_type=type(exc).__name__,
        )
        return await _fail(
            rt,
            loop,
            code="final_answer_failed",
            message="The final answer could not be generated.",
            details={},
        )
    context.mode = final.mode
    context.latest_output = final.output
    context.total_tokens += final.total_tokens
    context.total_cost_usd += final.cost_usd
    record_final_answer(
        context,
        output=final.output,
        total_tokens=final.total_tokens,
        cost_usd=final.cost_usd,
        duration_ms=int((perf_counter() - final_started) * 1000),
    )
    grounding = final.output.get("grounding", {})
    log_agent_event(
        event="agent.tool_loop.final_answer",
        organization_id=str(loop.organization_id),
        user_id=str(loop.user_id),
        run_id=str(loop.run_id),
        source=grounding.get("source"),
        not_found=final.output.get("not_found"),
        reason=grounding.get("reason"),
        citation_count=len(final.output.get("citations", [])),
        invalid_citation_count=grounding.get("invalid_citation_count", 0),
        verification_degraded=grounding.get("verification_degraded"),
        evidence_chunks=len(ctx.evidence.chunks),
        budget_reached=context.budget_reached,
        total_tokens=final.total_tokens,
    )
    return await rt._complete_run(
        session=loop.session,
        principal=loop.principal,
        run_id=loop.run_id,
        organization_id=loop.organization_id,
        user_id=loop.user_id,
        context=context,
        request_id=loop.request_id,
        runtime_ms=loop.elapsed_ms(),
    )
