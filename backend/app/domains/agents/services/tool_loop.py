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
4. the results go back to the model as ``tool`` messages, after the R13-05 guards
   (``tool_loop_guards``): flagged text is withheld by the context-injection scan, every
   tool message is wrapped in the conversation's untrusted boundary, and an identical
   repeated call is answered from the run's own results (too many end the run).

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
is never the answer). When the loop's budget check stops a run that has a grounded output,
the run completes with its last grounded answer, verified, and ``outcome.budget_reached``
names the budget; without one it fails with ``budget_exceeded``. When only the final
generation would break the token or cost cap (``tool_loop_finish``), the run is a budget
stop too, but without a usable grounded answer it completes as a not-found answer (reason
``budget_reached``): the loop itself finished and its tools found nothing it can keep. The
final answer is bounded by the runtime budget left (at least ``AGENT_TOOL_TIMEOUT_MS``).

The conversation is never stored (it holds document text). A worker that resumes a
``tool_loop`` run starts a new conversation after the completed steps, with their counters,
usage, and last grounded output restored.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from dataclasses import dataclass, field
from time import perf_counter
from typing import TYPE_CHECKING, Any

from app.core.config import settings
from app.core.llm_call_context import llm_task
from app.core.logging import log_agent_event
from app.core.token_profile import token_int, token_profile_scope
from app.domains.agents.schemas import (
    AgentBudgetConfig,
    AgentRuntimeMode,
    AgentRuntimeResult,
    ToolError,
    ToolErrorCode,
)
from app.domains.agents.services.run_stream import MODEL_COMPLETED
from app.domains.agents.services.runtime_outcome import _costs
from app.domains.agents.services.runtime_steps import (
    StepLoop,
    _cancel,
    _fail,
)
from app.domains.agents.services.tool_loop_answer import NOT_FOUND_RESPONSE
from app.domains.agents.services.tool_loop_budget import BUDGET_MESSAGES, exhausted_budget
from app.domains.agents.services.tool_loop_calls import (
    check_tool_call,
    tool_error_message,
)
from app.domains.agents.services.tool_loop_compaction import compact_history
from app.domains.agents.services.tool_loop_context import loop_cache_hints
from app.domains.agents.services.tool_loop_evidence import GROUNDED_TOOLS, RunEvidence, answer_key
from app.domains.agents.services.tool_loop_finish import complete_run
from app.domains.agents.services.tool_loop_guards import (
    REPEATED_CALLS,
    RepeatedCalls,
    call_key,
)
from app.domains.agents.services.tool_loop_setup import (
    SYSTEM_RULES,
    EngineSetup,
    prefix_cache_key,
    provider_tools,
)
from app.domains.agents.services.tool_loop_step import PendingCall, run_tool_step
from app.domains.agents.services.tool_result_guard import declare_tool_boundary, wire_messages
from app.domains.agents.services.usage_ledger import ledger_event, record_model_call
from app.domains.agents.services.usage_ledger import payload as ledger_payload
from app.domains.ai.providers.context import ProviderContext
from app.domains.ai.providers.factory import default_provider_factory
from app.domains.ai.providers.protocols import (
    ChatCompletionProvider,
    ChatCompletionRequest,
    ChatCompletionResponse,
    ChatMessage,
    ProviderToolCall,
    ProviderToolSpec,
)
from app.domains.chat.services.aux_llm import estimate_llm_cost
from app.domains.chat.services.untrusted_context import new_context_boundary
from app.domains.model_provider.services.token_profile_service import organization_token_profile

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
    # R13-05: results of the run's calls, for identical calls (``tool_loop_guards``).
    repeated: RepeatedCalls = field(default_factory=RepeatedCalls)
    # R13-05: a call whose approval was granted, run first after a worker resume.
    pending: PendingCall | None = None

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
        """The run under its organization's token profile (the tools it calls included)."""
        chosen = await organization_token_profile(ctx.loop.session, ctx.loop.organization_id)
        with token_profile_scope(chosen):
            return await self._run(ctx)

    async def _run(self, ctx: ToolLoopContext) -> AgentRuntimeResult:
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
        # R13-05: tool results reach the model inside this conversation's random boundary.
        boundary = new_context_boundary()
        messages: list[ChatMessage] = [declare_tool_boundary(initial_user_message(ctx), boundary)]
        resumed = await self._run_pending(ctx, messages)
        if resumed is not None:
            return resumed
        while True:
            compact_history(messages, keep_recent=token_int("agent_history_keep_recent_results"))
            wired = wire_messages(messages, boundary)
            stopped = await self._before_model_call(ctx, wired, tools)
            if stopped is not None:
                return stopped
            try:
                response = await self._call_model(ctx, provider, wired, tools)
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
            usage_ledger=ledger_payload(loop.context),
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
            cache_hints=loop_cache_hints(
                messages, last_call=loop.context.model_calls + 1 >= ctx.budget.max_steps
            ),
            prompt_cache_key=prefix_cache_key(tools),
        )
        loop.context.model_calls += 1
        call_started = perf_counter()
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
        call_cost = estimate_llm_cost(
            prompt_tokens,
            completion_tokens,
            provider_key=setup.provider_key,
            model_name=response.model or setup.model,
            cached_tokens=response.cached_prompt_tokens,
        )
        loop.context.total_cost_usd += call_cost
        record_model_call(
            loop.context,
            sequence=loop.context.model_calls,
            model=response.model or setup.model,
            input_tokens=prompt_tokens,
            output_tokens=completion_tokens,
            cached_tokens=max(0, int(response.cached_prompt_tokens or 0)),
            cost_usd=call_cost,
            stop_reason=response.stop_reason,
            duration_ms=int((perf_counter() - call_started) * 1000),
            tool_calls_requested=len(response.tool_calls),
        )
        await loop.events.emit(MODEL_COMPLETED, ledger_event(loop.context.ledger[-1]))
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
            call,
            schemas=schemas,
            organization_id=str(ctx.loop.organization_id),
            user_id=str(ctx.loop.user_id),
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
        cached = ctx.repeated.lookup(call_key(call.name, checked.arguments or {}))
        if cached is not None:
            return await self._repeated_call(ctx, call.name, cached)
        if ctx.loop.context.tool_calls_executed >= ctx.budget.max_tool_calls:
            return await self._budget_reached(ctx, "tool_calls")
        return await self._execute(ctx, call.name, dict(checked.arguments or {}))

    async def _repeated_call(
        self, ctx: ToolLoopContext, tool_name: str, cached: str
    ) -> str | AgentRuntimeResult:
        """An identical call: the earlier result again, counted; too many end the run."""
        loop = ctx.loop
        must_stop = ctx.repeated.record_repeat()
        log_agent_event(
            event="agent.tool_loop.repeated_call",
            organization_id=str(loop.organization_id),
            user_id=str(loop.user_id),
            run_id=str(loop.run_id),
            tool_name=tool_name,
            repeated_calls=ctx.repeated.count,
        )
        if must_stop:
            return await self._budget_reached(ctx, REPEATED_CALLS)
        return cached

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
        self,
        ctx: ToolLoopContext,
        name: str,
        arguments: dict[str, Any],
        *,
        sequence: int | None = None,
        approval_id: str | None = None,
    ) -> str | AgentRuntimeResult:
        if sequence is None:
            sequence = ctx.next_sequence
            ctx.next_sequence += 1
        outcome = await run_tool_step(
            self._rt,
            ctx,
            name=name,
            arguments=arguments,
            sequence=sequence,
            approval_id=approval_id,
        )
        if outcome.error is not None:
            return await self._invalid_call(ctx, outcome.error)
        if outcome.result is not None:
            return outcome.result
        return outcome.content

    async def _run_pending(
        self, ctx: ToolLoopContext, messages: list[ChatMessage]
    ) -> AgentRuntimeResult | None:
        """R13-05: the call an approval was granted for runs first after a resume."""
        pending = ctx.pending
        if pending is None:
            return None
        ctx.pending = None
        answered = await self._execute(
            ctx,
            pending.tool_name,
            dict(pending.arguments),
            sequence=pending.sequence,
            approval_id=pending.approval_id,
        )
        if isinstance(answered, AgentRuntimeResult):
            return answered
        call = ProviderToolCall(
            id=f"approved-{pending.sequence}",
            name=pending.tool_name,
            arguments=json.dumps(pending.arguments, ensure_ascii=False, default=str),
        )
        messages.append(ChatMessage(role="assistant", tool_calls=(call,)))
        messages.append(ChatMessage(role="tool", tool_call_id=call.id, content=answered))
        return None

    async def _complete(self, ctx: ToolLoopContext) -> AgentRuntimeResult:
        return await complete_run(self._rt, ctx)


def _answer_key(mode: AgentRuntimeMode) -> str:
    return answer_key(mode)
