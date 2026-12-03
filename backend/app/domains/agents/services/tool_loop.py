"""The ``tool_loop`` agent engine: the model chooses tools by native tool calling (R13-01).

``AgentToolLoop.run(ctx)`` repeats one iteration until the model answers without a tool
call or a limit is reached:

1. budget check before the model call: steps (model calls, ``AGENT_MAX_STEPS``), runtime,
   and the estimated tokens and cost of the next call against the run's caps;
2. one model call (``ChatCompletionRequest.messages``, ``tools``, ``cache_hints``) on the
   organization's ``agentic`` provider, bounded by the runtime budget left (a call still
   running when it runs out stops the run like the runtime budget);
3. every tool call the model asked for (at most ``AGENT_MAX_PARALLEL_TOOL_CALLS``) is
   validated (``tool_loop_calls``) and run through ``AgentToolExecutor``, which keeps
   authorization, budgets, redaction, audit, and safe errors;
4. the results go back to the model as ``tool`` messages.

An invalid call (unknown tool, tool outside the run's set, arguments that break the input
schema) is answered with a typed ``ToolError`` up to ``AGENT_TOOL_MAX_RETRY_ATTEMPTS``
times per run; the next one fails the run. Arguments naming another organization fail the
run at once (``authorization_failed``). Tool calls run one after another: they share the
run's database session.

The answer is the output of the last grounded tool (``answer_from_context``,
``summarize_document``, ``compare_documents``), whose citations and confidence come from the
grounded generation; a run that never produced one ends with a not-found answer, so the
loop never answers from model memory (R13-04 adds the final grounded generation). When a
budget stops a run that has a grounded output, the run completes with it and
``outcome.budget_reached`` names the budget; without one it fails with ``budget_exceeded``.

The conversation is never stored (it holds document text). A worker that resumes a
``tool_loop`` run starts a new conversation after the completed steps, with their counters,
usage, and last grounded output restored.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from dataclasses import dataclass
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
from app.domains.agents.services.runtime_steps import (
    StepLoop,
    _cancel,
    _fail,
    _finish_step,
    _start_step,
)
from app.domains.agents.services.tool_loop_calls import (
    CheckedCall,
    check_tool_call,
    tool_error_message,
)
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

NOT_FOUND_RESPONSE = "I could not find this information in the accessible document context."
# Completion tokens assumed for the next call when the profile sets no ``max_tokens``.
DEFAULT_COMPLETION_ESTIMATE = 1024
# Characters per token for the pre-call estimate (the same rule as stream usage estimates).
CHARS_PER_TOKEN = 4

# Tools whose output is a grounded answer, the mode it answers, and the answer key.
GROUNDED_TOOLS: dict[str, tuple[AgentRuntimeMode, str]] = {
    "answer_from_context": (AgentRuntimeMode.answer, "response"),
    "summarize_document": (AgentRuntimeMode.summarize, "summary"),
    "compare_documents": (AgentRuntimeMode.compare, "comparison"),
}


class _RuntimeBudgetTimeout(Exception):
    """The model call outlived the run's remaining runtime budget."""


_BUDGET_MESSAGES = {
    "steps": "Step budget exceeded",
    "tool_calls": "Tool-call budget exceeded",
    "runtime": "Runtime budget exceeded",
    "tokens": "Token budget exceeded",
    "cost": "Cost budget exceeded",
}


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

    def record_grounded(self, tool_name: str, output: dict[str, Any]) -> None:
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
        """The budget the next model call would break, compared before the call."""
        budget = ctx.budget
        context = ctx.loop.context
        if context.model_calls >= budget.max_steps:
            return "steps"
        if ctx.loop.elapsed_ms() > budget.max_runtime_ms:
            return "runtime"
        prompt_estimate = estimate_prompt_tokens(messages, tools)
        completion_estimate = ctx.setup.max_tokens or DEFAULT_COMPLETION_ESTIMATE
        if budget.max_total_tokens is not None and (
            context.total_tokens + prompt_estimate + completion_estimate > budget.max_total_tokens
        ):
            return "tokens"
        if budget.max_total_cost_usd is not None:
            estimate = estimate_llm_cost(
                prompt_estimate,
                completion_estimate,
                provider_key=ctx.setup.provider_key,
                model_name=ctx.setup.model,
            )
            if context.total_cost_usd + estimate > budget.max_total_cost_usd:
                return "cost"
        return None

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
            message=_BUDGET_MESSAGES[kind],
            details={"budget": kind},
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
        if ctx.grounded_tool is not None and ctx.grounded_output is not None:
            context.mode = GROUNDED_TOOLS[ctx.grounded_tool][0]
            context.latest_output = ctx.grounded_output
        else:
            context.latest_output = {
                _answer_key(context.mode): NOT_FOUND_RESPONSE,
                "not_found": True,
                "citations": [],
                "confidence": {},
            }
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
    keys = {grounded_mode: key for grounded_mode, key in GROUNDED_TOOLS.values()}
    return keys.get(mode, "response")


def loop_step_budget(budget: AgentBudgetConfig) -> AgentBudgetConfig:
    """The step loop's copy of the budget: token and cost caps are checked before each
    model call by the tool loop, not after each step."""
    return budget.model_copy(update={"max_total_tokens": None, "max_total_cost_usd": None})
