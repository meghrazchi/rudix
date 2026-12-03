"""The ``tool_loop`` agent engine: the model chooses tools by native tool calling (R13-01).

``AgentToolLoop.run(ctx)`` repeats one iteration until the model answers without a tool
call or a limit is reached:

1. budget check before the model call (``tool_loop_budget``): steps (model calls,
   ``AGENT_MAX_STEPS``), runtime, and the estimated tokens and cost of the next call
   against the run's caps;
2. one model call (``ChatCompletionRequest.messages``, ``tools``, ``cache_hints``) on the
   organization's ``agentic`` provider, bounded by the runtime budget left (a call still
   running when it runs out stops the run like the runtime budget); the run's running
   token and cost totals are written to ``agent_runs.costs`` after the call, so a resumed
   run keeps the usage of calls whose steps never completed;
3. every tool call the model asked for (at most ``AGENT_MAX_PARALLEL_TOOL_CALLS``) is
   validated (``tool_loop_calls``) and run through ``AgentToolExecutor``, which keeps
   authorization, budgets, redaction, audit, and safe errors;
4. the results go back to the model as ``tool`` messages.

An invalid call (unknown tool, tool outside the run's set, arguments that break the input
schema) is answered with a typed ``ToolError`` up to ``AGENT_TOOL_MAX_RETRY_ATTEMPTS``
times per run; the next one fails the run. Arguments naming another organization fail the
run at once (``authorization_failed``). Tool calls run one after another: they share the
run's database session.

The answer (R13-04, ``tool_loop_answer``) goes through the chat pipeline's grounded
generation and verification, fed only with the chunks the run's tools retrieved
(``tool_loop_evidence``): one grounded tool answer is verified as it is, more evidence is
answered by one new grounded generation; an answer without a valid chunk citation becomes a
not-found answer, so the loop never answers from model memory (the model's own closing text
is never the answer). When a budget stops a run that has a grounded output, the run
completes with its last grounded answer, verified, and ``outcome.budget_reached`` names the
budget; without one it fails with ``budget_exceeded``.

The conversation is never stored (it holds document text). A worker that resumes a
``tool_loop`` run starts a new conversation after the completed steps, with their counters,
usage, and last grounded output restored.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from time import perf_counter
from typing import TYPE_CHECKING, Any

from app.core.config import settings
from app.core.llm_call_context import llm_task
from app.core.logging import log_agent_event
from app.domains.agents.schemas import (
    AgentBudgetConfig,
    AgentRuntimeMode,
    AgentRuntimeResult,
    PlannedToolSelection,
    ToolCall,
    ToolError,
    ToolErrorCode,
)
from app.domains.agents.services.run_stream import STEP_COMPLETED, STEP_STARTED
from app.domains.agents.services.runtime_outcome import _costs
from app.domains.agents.services.runtime_steps import (
    StepLoop,
    _cancel,
    _fail,
    _finish_step,
    _start_step,
)
from app.domains.agents.services.tool_loop_answer import NOT_FOUND_RESPONSE
from app.domains.agents.services.tool_loop_budget import (
    BUDGET_MESSAGES,
    exhausted_budget,
    final_generation_budget,
)
from app.domains.agents.services.tool_loop_calls import (
    CheckedCall,
    check_tool_call,
    tool_error_message,
)
from app.domains.agents.services.tool_loop_compaction import compact_history
from app.domains.agents.services.tool_loop_evidence import GROUNDED_TOOLS, RunEvidence, answer_key
from app.domains.agents.services.tool_loop_setup import (
    SYSTEM_RULES,
    EngineSetup,
    prefix_cache_key,
    provider_tools,
)
from app.domains.ai.providers.context import ProviderContext
from app.domains.ai.providers.factory import default_provider_factory
from app.domains.ai.providers.protocols import (
    CacheHint,
    ChatCompletionProvider,
    ChatCompletionRequest,
    ChatCompletionResponse,
    ChatMessage,
    ProviderToolCall,
    ProviderToolSpec,
)
from app.domains.chat.services.aux_llm import estimate_llm_cost
from app.models.enums import AgentRunStatus, AgentStepStatus

if TYPE_CHECKING:
    from app.domains.agents.services.runtime import AgentRuntime

ProviderFactory = Callable[[ProviderContext, str | None], ChatCompletionProvider]

__all__ = ["GROUNDED_TOOLS", "NOT_FOUND_RESPONSE", "AgentToolLoop", "ToolLoopContext"]


class _RuntimeBudgetTimeout(Exception):
    """The model call outlived the run's remaining runtime budget."""


def _default_provider_factory(
    ctx: ProviderContext, provider_key: str | None
) -> ChatCompletionProvider:
    return default_provider_factory.get_chat_provider_for(ctx, provider_key)


@dataclass
class ToolLoopContext:
    """One ``tool_loop`` run: the step loop state, the engine setup, and the real budget
    (``loop.budget`` has no token or cost cap; this loop checks them before each call)."""

    loop: StepLoop
    setup: EngineSetup
    budget: AgentBudgetConfig
    next_sequence: int = 1
    grounded_tool: str | None = None
    grounded_output: dict[str, Any] | None = None
    # R13-04: the chunks the run's tools retrieved; the final answer is built from them.
    evidence: RunEvidence = field(default_factory=RunEvidence)

    def record_grounded(self, tool_name: str, output: dict[str, Any]) -> None:
        self.evidence.record(tool_name, output)
        if tool_name in GROUNDED_TOOLS:
            self.grounded_tool = tool_name
            self.grounded_output = output


def initial_user_message(ctx: ToolLoopContext) -> ChatMessage:
    request = ctx.loop.request
    lines = [f"Objective: {request.objective}"]
    if request.question:
        lines.append(f"Question: {request.question}")
    if request.document_query:
        lines.append(f"Document search hint: {request.document_query}")
    selected = ctx.loop.context.selected_document_ids
    if selected:
        lines.append("Documents in scope (IDs): " + ", ".join(selected[:20]))
    return ChatMessage(role="user", content="\n".join(lines))


class AgentToolLoop:
    """Runs one ``tool_loop`` run to its end (completed, failed, cancelled, or waiting)."""

    def __init__(self, rt: AgentRuntime, *, provider_factory: ProviderFactory | None = None):
        self._rt = rt
        self._provider_factory = provider_factory or _default_provider_factory

    async def run(self, ctx: ToolLoopContext) -> AgentRuntimeResult:
        loop = ctx.loop
        provider = self._provider_factory(
            ProviderContext(
                organization_id=loop.organization_id,
                task_type="agentic",
                request_id=loop.request_id,
            ),
            ctx.setup.provider_key,
        )
        tools = provider_tools(self._rt._registry, ctx.setup.tool_names)
        schemas = {tool.name: tool.parameters for tool in tools}
        messages: list[ChatMessage] = [initial_user_message(ctx)]
        while True:
            compact_history(messages, keep_recent=settings.agent_history_keep_recent_results)
            stopped = await self._before_model_call(ctx, messages, tools)
            if stopped is not None:
                return stopped
            try:
                response = await self._call_model(ctx, provider, messages, tools)
            except _RuntimeBudgetTimeout:
                return await self._budget_reached(ctx, "runtime")
            except Exception as exc:
                log_agent_event(
                    event="agent.tool_loop.provider_error",
                    organization_id=str(loop.organization_id),
                    user_id=str(loop.user_id),
                    run_id=str(loop.run_id),
                    error_type=type(exc).__name__,
                )
                return await _fail(
                    self._rt,
                    loop,
                    code="provider_error",
                    message="The model provider could not complete the request.",
                    details={},
                )
            await self._record_usage(ctx)
            if not response.tool_calls:
                return await self._complete(ctx)
            messages.append(
                ChatMessage(
                    role="assistant", content=response.content, tool_calls=response.tool_calls
                )
            )
            for index, call in enumerate(response.tool_calls):
                answered = await self._answer_call(ctx, call, index, schemas)
                if isinstance(answered, AgentRuntimeResult):
                    return answered
                messages.append(ChatMessage(role="tool", tool_call_id=call.id, content=answered))

    async def _before_model_call(
        self, ctx: ToolLoopContext, messages: list[ChatMessage], tools: list[ProviderToolSpec]
    ) -> AgentRuntimeResult | None:
        loop = ctx.loop
        if loop.cancel_signal is not None and loop.cancel_signal():
            return await _cancel(self._rt, loop, "cancelled_by_signal")
        if await self._rt._is_cancelled_run(
            session=loop.session, run_id=loop.run_id, organization_id=loop.organization_id
        ):
            return await _cancel(self._rt, loop, "cancelled_in_persistence")
        kind = self._exhausted_budget(ctx, messages, tools)
        if kind is not None:
            return await self._budget_reached(ctx, kind)
        return None

    def _exhausted_budget(
        self, ctx: ToolLoopContext, messages: list[ChatMessage], tools: list[ProviderToolSpec]
    ) -> str | None:
        return exhausted_budget(
            budget=ctx.budget,
            context=ctx.loop.context,
            elapsed_ms=ctx.loop.elapsed_ms(),
            setup=ctx.setup,
            messages=messages,
            tools=tools,
        )

    async def _budget_reached(self, ctx: ToolLoopContext, kind: str) -> AgentRuntimeResult:
        loop = ctx.loop
        log_agent_event(
            event="agent.tool_loop.budget_reached",
            organization_id=str(loop.organization_id),
            user_id=str(loop.user_id),
            run_id=str(loop.run_id),
            budget=kind,
            model_calls=loop.context.model_calls,
            tool_calls_executed=loop.context.tool_calls_executed,
            total_tokens=loop.context.total_tokens,
        )
        if ctx.grounded_output is not None:
            loop.context.budget_reached = kind
            return await self._complete(ctx)
        return await _fail(
            self._rt,
            loop,
            code="budget_exceeded",
            message=BUDGET_MESSAGES[kind],
            details={"budget": kind},
        )

    async def _record_usage(self, ctx: ToolLoopContext) -> None:
        """Write the run's running totals; the next checkpoint commits them."""
        loop = ctx.loop
        await self._rt._repository.update_agent_run(
            loop.session,
            agent_run_id=loop.run_id,
            organization_id=loop.organization_id,
            costs=_costs(loop.context),
        )

    async def _call_model(
        self,
        ctx: ToolLoopContext,
        provider: ChatCompletionProvider,
        messages: list[ChatMessage],
        tools: list[ProviderToolSpec],
    ) -> ChatCompletionResponse:
        loop = ctx.loop
        setup = ctx.setup
        request = ChatCompletionRequest(
            prompt="",
            model=setup.model,
            temperature=setup.temperature if setup.temperature is not None else 0.0,
            json_mode=False,
            max_tokens=setup.max_tokens,
            system_message=SYSTEM_RULES,
            messages=list(messages),
            tools=tools,
            tool_choice="auto",
            cache_hints=[CacheHint(target="system")],
            prompt_cache_key=prefix_cache_key(tools),
        )
        loop.context.model_calls += 1
        remaining_ms = max(0, ctx.budget.max_runtime_ms - loop.elapsed_ms())
        with llm_task("agentic", user_id=str(loop.user_id)):
            deadline = asyncio.timeout(remaining_ms / 1000)
            try:
                async with deadline:
                    response = await provider.complete(request)
            except TimeoutError as exc:
                if deadline.expired():
                    raise _RuntimeBudgetTimeout from exc
                raise
        prompt_tokens = max(0, int(response.prompt_tokens or 0))
        completion_tokens = max(0, int(response.completion_tokens or 0))
        loop.context.total_tokens += prompt_tokens + completion_tokens
        loop.context.total_cost_usd += estimate_llm_cost(
            prompt_tokens,
            completion_tokens,
            provider_key=setup.provider_key,
            model_name=response.model or setup.model,
            cached_tokens=response.cached_prompt_tokens,
        )
        log_agent_event(
            event="agent.tool_loop.model_call",
            organization_id=str(loop.organization_id),
            user_id=str(loop.user_id),
            run_id=str(loop.run_id),
            model_call=loop.context.model_calls,
            tool_calls_requested=len(response.tool_calls),
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            cached_tokens=response.cached_prompt_tokens,
            stop_reason=response.stop_reason,
        )
        return response

    async def _answer_call(
        self,
        ctx: ToolLoopContext,
        call: ProviderToolCall,
        index: int,
        schemas: dict[str, Any],
    ) -> str | AgentRuntimeResult:
        """The ``tool`` message content for ``call``, or the result that ends the run."""
        if index >= settings.agent_max_parallel_tool_calls:
            return tool_error_message(
                ToolError(
                    code=ToolErrorCode.budget_exceeded,
                    safe_message="Too many tool calls in one step; call it again later.",
                )
            )
        checked = check_tool_call(
            call, schemas=schemas, organization_id=str(ctx.loop.organization_id)
        )
        if checked.is_cross_organization:
            assert checked.error is not None
            log_agent_event(
                event="agent.tool_loop.cross_organization_rejected",
                organization_id=str(ctx.loop.organization_id),
                user_id=str(ctx.loop.user_id),
                run_id=str(ctx.loop.run_id),
                tool_name=call.name,
            )
            return await _fail(
                self._rt,
                ctx.loop,
                code=checked.error.code.value,
                message=checked.error.safe_message,
                details={"tool_name": call.name},
            )
        if not checked.is_valid:
            assert checked.error is not None
            return await self._invalid_call(ctx, checked.error)
        if ctx.loop.context.tool_calls_executed >= ctx.budget.max_tool_calls:
            return await self._budget_reached(ctx, "tool_calls")
        return await self._execute(ctx, checked)

    async def _invalid_call(
        self, ctx: ToolLoopContext, error: ToolError
    ) -> str | AgentRuntimeResult:
        loop = ctx.loop
        loop.context.invalid_tool_calls += 1
        log_agent_event(
            event="agent.tool_loop.invalid_call",
            organization_id=str(loop.organization_id),
            user_id=str(loop.user_id),
            run_id=str(loop.run_id),
            error_code=error.code.value,
            invalid_tool_calls=loop.context.invalid_tool_calls,
        )
        if loop.context.invalid_tool_calls > settings.agent_tool_max_retry_attempts:
            return await _fail(
                self._rt,
                loop,
                code=error.code.value,
                message=error.safe_message,
                details={"invalid_tool_calls": loop.context.invalid_tool_calls},
            )
        return tool_error_message(error)

    async def _execute(
        self, ctx: ToolLoopContext, checked: CheckedCall
    ) -> str | AgentRuntimeResult:
        rt = self._rt
        loop = ctx.loop
        name = checked.call.name
        arguments = dict(checked.arguments or {})
        sequence = ctx.next_sequence
        ctx.next_sequence += 1
        selection = PlannedToolSelection(
            step_name=f"tool_loop_{sequence}_{name}"[:120], tool_name=name, arguments=arguments
        )
        step_started_perf = perf_counter()
        step = await _start_step(rt, loop, sequence, selection, arguments)
        await loop.emit_step(STEP_STARTED, sequence, selection, status="running")
        await loop.save()
        tool_result = await rt._executor.execute(
            session=loop.session,
            call=ToolCall(
                run_id=str(loop.run_id),
                tool_name=name,
                organization_id=str(loop.organization_id),
                user_id=str(loop.user_id),
                arguments=arguments,
                approval_id=loop.request.approval_ids.get(name),
            ),
            principal=loop.principal,
            request_id=loop.request_id,
        )
        loop.context.tool_calls_executed += 1
        await loop.save()
        error = tool_result.error
        if error is not None and error.code is ToolErrorCode.validation_failed:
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
            return await self._invalid_call(ctx, error)
        result = await _finish_step(
            rt, loop, step, sequence, selection, tool_result, step_started_perf
        )
        if result is None or result.status != AgentRunStatus.waiting_approval.value:
            status = "completed" if result is None else "failed"
            await loop.emit_step(STEP_COMPLETED, sequence, selection, status=status)
        await loop.save()
        if result is not None:
            return result
        output = tool_result.output or {}
        ctx.record_grounded(name, output)
        return json.dumps(output, ensure_ascii=False, default=str)

    async def _complete(self, ctx: ToolLoopContext) -> AgentRuntimeResult:
        loop = ctx.loop
        context = loop.context
        # A new final generation that would break the token or cost cap makes the run a
        # budget stop: its last grounded answer is verified, or it is not found.
        context.budget_reached = context.budget_reached or final_generation_budget(
            budget=ctx.budget, context=context, setup=ctx.setup, evidence=ctx.evidence
        )
        try:
            # A savepoint: a database error in the final answer's reads leaves the session
            # usable, so the safe ``final_answer_failed`` record is still written.
            async with loop.session.begin_nested():
                final = await self._rt._tool_loop_final_answer.build(
                    session=loop.session,
                    principal=loop.principal,
                    organization_id=loop.organization_id,
                    question=context.question,
                    mode=context.mode,
                    evidence=ctx.evidence,
                    budget_reached=context.budget_reached is not None,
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
                self._rt,
                loop,
                code="final_answer_failed",
                message="The final answer could not be generated.",
                details={},
            )
        context.mode = final.mode
        context.latest_output = final.output
        context.total_tokens += final.total_tokens
        context.total_cost_usd += final.cost_usd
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
            evidence_chunks=len(ctx.evidence.chunks),
            budget_reached=context.budget_reached,
            total_tokens=final.total_tokens,
        )
        return await self._rt._complete_run(
            session=loop.session,
            principal=loop.principal,
            run_id=loop.run_id,
            organization_id=loop.organization_id,
            user_id=loop.user_id,
            context=context,
            request_id=loop.request_id,
            runtime_ms=loop.elapsed_ms(),
        )


def _answer_key(mode: AgentRuntimeMode) -> str:
    return answer_key(mode)
