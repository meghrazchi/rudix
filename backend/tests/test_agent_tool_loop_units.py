"""Units of the ``tool_loop`` engine: schemas, call checks, setup, budgets, resume (R13-01)."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from decimal import Decimal
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.models import AuthenticatedPrincipal
from app.core.config import settings
from app.domains.agents.repositories import AgentRunRepository
from app.domains.agents.schemas import (
    AgentBudgetConfig,
    AgentRuntimeEngine,
    AgentRuntimeMode,
    AgentRuntimeRequest,
    ToolCall,
    ToolEffectPolicy,
    ToolErrorCode,
    ToolSpec,
    ToolSurface,
)
from app.domains.agents.services import AgentRuntime, ToolRegistry
from app.domains.agents.services import tool_loop as tool_loop_module
from app.domains.agents.services import tool_loop_setup as loop_setup
from app.domains.agents.services.run_stream import NullRunEvents
from app.domains.agents.services.runtime_context import _RuntimeContext, resolve_budget
from app.domains.agents.services.runtime_outcome import build_outcome
from app.domains.agents.services.tool_input_schemas import (
    TOOL_INPUT_SCHEMAS,
    input_schema_for,
    validate_value,
)
from app.domains.agents.services.tool_loop import (
    AgentToolLoop,
    ToolLoopContext,
    _answer_key,
    initial_user_message,
)
from app.domains.agents.services.tool_loop_calls import check_tool_call
from app.domains.agents.services.tool_loop_resume import (
    is_tool_loop_planning,
    restore_tool_loop_state,
)
from app.domains.agents.services.tool_loop_setup import (
    EngineSetup,
    prefix_cache_key,
    provider_tools,
    resolve_engine,
    select_loop_tools,
)
from app.domains.ai.providers.context import ProviderContext
from app.domains.ai.providers.protocols import (
    ChatCompletionRequest,
    ChatCompletionResponse,
    ProviderToolCall,
)
from app.models import Organization, User
from app.models.enums import AgentRunStatus, AgentStepStatus

DOC = "11111111-1111-1111-1111-111111111111"


def _principal(org: UUID | str, role: str = "viewer") -> AuthenticatedPrincipal:
    return AuthenticatedPrincipal(
        user_id=str(uuid4()),
        organization_id=str(org),
        email=None,
        roles=[role],
        auth_provider="app",
    )


# --- input schemas ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("value", "schema", "expected"),
    [
        ({"a": 1}, {"type": "object", "properties": {}}, None),
        ("x", {"type": "unknown"}, None),
        ([], {"type": "object"}, "arguments must be an object"),
        (1, {"type": "string"}, "arguments must be a string"),
        ("", {"type": "string", "minLength": 1}, "arguments is too short"),
        ("abc", {"type": "string", "maxLength": 2}, "arguments is too long"),
        ("x", {"type": "string", "enum": ["y"]}, "arguments must be one of the allowed values"),
        ("nope", {"type": "string", "format": "uuid"}, "arguments must be a UUID"),
        (True, {"type": "integer"}, "arguments must be an integer"),
        (0, {"type": "integer", "minimum": 1}, "arguments is below the minimum"),
        (9, {"type": "integer", "maximum": 5}, "arguments is above the maximum"),
        ("yes", {"type": "boolean"}, "arguments must be a boolean"),
        (True, {"type": "boolean"}, None),
        ("x", {"type": "array"}, "arguments must be an array"),
        ([], {"type": "array", "minItems": 1}, "arguments has too few items"),
        ([1, 2], {"type": "array", "maxItems": 1}, "arguments has too many items"),
        (
            [1, "x"],
            {"type": "array", "items": {"type": "integer"}},
            "arguments[1] must be an integer",
        ),
        ([1], {"type": "array", "items": {"type": "integer"}}, None),
        ({}, {"type": "object", "required": ["q"]}, "arguments.q is required"),
        (
            {"z": 1},
            {"type": "object", "properties": {}, "additionalProperties": False},
            "arguments has an unsupported argument",
        ),
    ],
)
def test_validate_value_rules(value: Any, schema: dict[str, Any], expected: str | None) -> None:
    assert validate_value(value, schema) == expected


def test_every_loop_tool_has_a_closed_object_schema() -> None:
    for name in loop_setup.LOOP_TOOL_NAMES:
        schema = input_schema_for(name)
        assert schema is not None
        assert schema["type"] == "object"
        assert schema["additionalProperties"] is False
    assert input_schema_for("documents.delete") is None
    assert set(TOOL_INPUT_SCHEMAS) == set(loop_setup.LOOP_TOOL_NAMES)


# --- call checks -------------------------------------------------------------------------


def _check(name: str, arguments: str, org: str = "org-a") -> Any:
    return check_tool_call(
        ProviderToolCall(id="c1", name=name, arguments=arguments),
        schemas=TOOL_INPUT_SCHEMAS,
        organization_id=org,
    )


def test_check_tool_call_outcomes() -> None:
    valid = _check("search_documents", json.dumps({"query": "x", "organization_id": "ORG-A"}))
    assert valid.is_valid and valid.arguments == {"query": "x"}
    assert not valid.is_cross_organization

    assert _check("search_documents", "").arguments == {}
    assert _check("search_documents", "[1]").error.code is ToolErrorCode.validation_failed
    assert _check("search_documents", "{bad").error.code is ToolErrorCode.validation_failed
    assert _check("nope", "{}").error.code is ToolErrorCode.tool_unavailable

    nested = _check(
        "compare_documents",
        json.dumps({"document_ids": [DOC, DOC], "filters": [{"tenant_id": "org-b"}]}),
    )
    assert nested.is_cross_organization
    deep = _check("search_documents", json.dumps({"query": {"org_id": "org-b"}}))
    assert deep.is_cross_organization


# --- setup -------------------------------------------------------------------------------


def _spec(name: str, **overrides: Any) -> ToolSpec:
    values: dict[str, Any] = {
        "name": name,
        "description": f"Tool {name} for selection tests.",
        "capability": "documents.read",
        "effect_policy": ToolEffectPolicy.read_only,
        "required_roles": ["viewer"],
        "surfaces": [ToolSurface.api],
    }
    values.update(overrides)
    return ToolSpec(**values)


def _handler(call: ToolCall, principal: AuthenticatedPrincipal) -> dict[str, Any]:
    del call, principal
    return {}


def test_select_loop_tools_filters_by_policy_surface_role_and_schema() -> None:
    registry = ToolRegistry()
    registry.register_tool(spec=_spec("search_documents"), handler=_handler)
    registry.register_tool(
        spec=_spec("answer_from_context", effect_policy=ToolEffectPolicy.side_effect),
        handler=_handler,
    )
    registry.register_tool(
        spec=_spec("compare_documents", surfaces=[ToolSurface.mcp]), handler=_handler
    )
    registry.register_tool(
        spec=_spec("summarize_document", required_roles=["admin"]), handler=_handler
    )
    registry.register_spec(_spec("get_document_detail"))  # no handler
    registry.register_tool(spec=_spec("evaluations_run"), handler=_handler)  # no schema

    assert select_loop_tools(registry, _principal(uuid4())) == ("search_documents",)
    tools = provider_tools(registry, ("search_documents", "evaluations_run", "unknown_tool"))
    assert [tool.name for tool in tools] == ["search_documents"]
    assert prefix_cache_key(tools) == prefix_cache_key(list(tools))
    assert prefix_cache_key(tools).startswith("agent-")
    assert len(prefix_cache_key(tools)) <= 64


def test_engine_setup_round_trips_through_the_planning_step() -> None:
    setup = EngineSetup(
        engine=AgentRuntimeEngine.tool_loop,
        fallback_reason=None,
        provider_key="anthropic",
        model="claude-x",
        temperature=0.2,
        max_tokens=512,
        tool_names=("search_documents",),
    )
    assert EngineSetup.from_planning_outputs(setup.planning_outputs()) == setup
    bare = EngineSetup.from_planning_outputs({"tools": "x", "provider_key": 3})
    assert bare.tool_names == ()
    assert bare.provider_key is None
    assert bare.temperature is None and bare.max_tokens is None
    assert EngineSetup().observations() == {
        "runtime_engine": "plan",
        "runtime_engine_fallback": "not_requested",
    }


@pytest.mark.asyncio
async def test_resolve_engine_uses_the_agentic_profile(monkeypatch: pytest.MonkeyPatch) -> None:
    plan_setup = await resolve_engine(
        SimpleNamespace(),  # type: ignore[arg-type]
        session=None,  # type: ignore[arg-type]
        organization_id=uuid4(),
        principal=_principal(uuid4()),
    )
    assert plan_setup == EngineSetup()
    monkeypatch.setattr(settings, "agent_runtime_mode", "tool_loop")
    profile = SimpleNamespace(
        provider_type="openai", base_model="gpt-x", temperature=None, max_tokens=256
    )
    seen: dict[str, Any] = {}

    async def _profile(session: Any, *, organization_id: UUID, task_type: Any) -> Any:
        seen["task_type"] = task_type
        return profile

    monkeypatch.setattr(loop_setup, "resolve_task_profile_cached", _profile)
    registry = ToolRegistry()
    registry.register_tool(spec=_spec("search_documents"), handler=_handler)
    rt = SimpleNamespace(_registry=registry)
    org = uuid4()

    setup = await resolve_engine(rt, session=None, organization_id=org, principal=_principal(org))  # type: ignore[arg-type]
    assert setup.is_tool_loop
    assert setup.model == "gpt-x" and setup.max_tokens == 256
    assert seen["task_type"].value == "agentic"

    setup = await resolve_engine(
        rt,  # type: ignore[arg-type]
        session=None,  # type: ignore[arg-type]
        organization_id=org,
        principal=_principal(org, role="member"),
    )
    assert setup.fallback_reason == loop_setup.FALLBACK_NO_TOOLS


# --- budgets and helpers -----------------------------------------------------------------


def test_resolve_budget_defaults_and_request_caps(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "agent_run_max_total_tokens", 1000)
    monkeypatch.setattr(settings, "agent_run_max_cost_usd", Decimal("0.5"))
    assert resolve_budget(None).max_total_tokens is None
    loop_default = resolve_budget(None, tool_loop=True)
    assert loop_default.max_total_tokens == 1000
    assert loop_default.max_total_cost_usd == Decimal("0.5")
    requested = AgentBudgetConfig(max_total_tokens=5000, max_total_cost_usd=Decimal("0.1"))
    capped = resolve_budget(requested, tool_loop=True)
    assert capped.max_total_tokens == 1000
    assert capped.max_total_cost_usd == Decimal("0.1")
    assert resolve_budget(requested).max_total_tokens == 5000
    assert resolve_budget(AgentBudgetConfig(), tool_loop=True).max_total_tokens == 1000


def test_answer_key_and_outcome_budget_note() -> None:
    assert _answer_key(AgentRuntimeMode.compare) == "comparison"
    assert _answer_key(AgentRuntimeMode.auto) == "response"
    context = _RuntimeContext(mode=AgentRuntimeMode.answer, question="q", selected_document_ids=[])
    context.budget_reached = "tokens"
    assert build_outcome(context=context).budget_reached == "tokens"


def _loop_ctx(**request_kwargs: Any) -> ToolLoopContext:
    request = AgentRuntimeRequest(objective="Compare the policies", **request_kwargs)
    context = _RuntimeContext(
        mode=AgentRuntimeMode.answer, question="q", selected_document_ids=[DOC]
    )
    loop = SimpleNamespace(
        request=request,
        context=context,
        organization_id=uuid4(),
        user_id=uuid4(),
        run_id=uuid4(),
        request_id=None,
        elapsed_ms=lambda: 10_000,
    )
    return ToolLoopContext(
        loop=loop,  # type: ignore[arg-type]
        setup=EngineSetup(engine=AgentRuntimeEngine.tool_loop, fallback_reason=None),
        budget=AgentBudgetConfig(max_runtime_ms=500),
    )


def test_initial_message_names_question_hint_and_scope() -> None:
    ctx = _loop_ctx(question="Which is stricter?", document_query="policy")
    text = initial_user_message(ctx).text
    assert "Question: Which is stricter?" in text
    assert "Document search hint: policy" in text
    assert DOC in text
    ctx.loop.context.selected_document_ids = []
    assert "Documents in scope" not in initial_user_message(ctx).text


def test_runtime_budget_is_checked_before_the_model_call() -> None:
    loop = AgentToolLoop(SimpleNamespace())  # type: ignore[arg-type]
    assert loop._exhausted_budget(_loop_ctx(), [], []) == "runtime"


def test_default_provider_factory_binds_the_organization(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[Any] = []

    class _Factory:
        def get_chat_provider_for(self, ctx: ProviderContext, key: str | None) -> str:
            calls.append((ctx, key))
            return "provider"

    monkeypatch.setattr(tool_loop_module, "default_provider_factory", _Factory())
    ctx = ProviderContext(organization_id=uuid4(), task_type="agentic")
    assert tool_loop_module._default_provider_factory(ctx, "openai") == "provider"
    assert calls == [(ctx, "openai")]
    assert (
        AgentToolLoop(SimpleNamespace())._provider_factory
        is tool_loop_module._default_provider_factory
    )  # type: ignore[arg-type]


# --- resume ------------------------------------------------------------------------------


def _step(sequence: int, status: str, tool: str, **extra: Any) -> Any:
    return SimpleNamespace(
        id=uuid4(),
        sequence=sequence,
        status=status,
        inputs_json={"tool_name": tool},
        outputs_json=extra.get("outputs", {}),
        metrics_json=extra.get("metrics", {}),
        duration_ms=extra.get("duration_ms", 5),
    )


def test_restore_tool_loop_state_counts_steps_and_keeps_the_grounded_output() -> None:
    run = SimpleNamespace(observations_json={"mode": "bogus"})
    planning = SimpleNamespace(observation_json=None, outputs_json={"runtime_engine": "tool_loop"})
    request = AgentRuntimeRequest(objective="Answer it", document_ids=[DOC])
    steps = [
        _step(
            1,
            "completed",
            "answer_from_context",
            outputs={"response": "A"},
            metrics={"total_tokens": 300, "total_cost_usd": "0.02"},
        ),
        _step(2, "failed", "search_documents"),
        _step(3, "completed", "search_documents", metrics={"total_cost_usd": "bad"}),
    ]
    context, tool, output, next_sequence = restore_tool_loop_state(
        run=run,
        request=request,
        planning=planning,
        steps=steps,  # type: ignore[arg-type]
    )
    assert is_tool_loop_planning(planning)  # type: ignore[arg-type]
    assert not is_tool_loop_planning(SimpleNamespace(outputs_json=None))  # type: ignore[arg-type]
    assert context.mode is AgentRuntimeMode.answer
    assert context.selected_document_ids == [DOC]
    assert (context.steps_executed, context.tool_calls_executed, context.model_calls) == (2, 3, 3)
    assert context.total_tokens == 300
    assert context.total_cost_usd == Decimal("0.02")
    assert tool == "answer_from_context" and output == {"response": "A"}
    assert next_sequence == 4


@pytest.mark.asyncio
async def test_worker_resume_of_a_tool_loop_run_continues_after_the_steps_taken(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(tool_loop_module, "estimate_llm_cost", lambda *_a, **_k: Decimal("0"))
    org = Organization(name="Resume Loop Org", slug="resume-loop-org")
    db_session.add(org)
    await db_session.flush()
    user = User(organization_id=org.id, external_auth_id="resume-loop", email="rl@example.com")
    db_session.add(user)
    await db_session.flush()

    async def _answer(call: ToolCall, principal: AuthenticatedPrincipal) -> dict[str, Any]:
        del call, principal
        return {"response": "Fresh answer", "not_found": False, "citations": [{"chunk_id": "c"}]}

    registry = ToolRegistry()
    registry.register_tool(spec=_spec("answer_from_context"), handler=_answer)
    requests: list[ChatCompletionRequest] = []
    responses = [
        ChatCompletionResponse(
            content="",
            model="m",
            prompt_tokens=10,
            completion_tokens=1,
            total_tokens=11,
            latency_ms=1,
            tool_calls=(
                ProviderToolCall(id="c", name="answer_from_context", arguments='{"question":"q"}'),
            ),
        ),
        ChatCompletionResponse(
            content="ok",
            model="m",
            prompt_tokens=5,
            completion_tokens=1,
            total_tokens=6,
            latency_ms=1,
        ),
    ]

    class _Provider:
        async def complete(self, request: ChatCompletionRequest) -> ChatCompletionResponse:
            requests.append(request)
            return responses.pop(0)

    runtime = AgentRuntime(
        registry=registry, tool_loop_provider_factory=lambda ctx, key: _Provider()
    )
    repository = AgentRunRepository()
    run = await repository.create_agent_run(
        db_session,
        organization_id=org.id,
        user_id=user.id,
        status=AgentRunStatus.running.value,
        surface="api",
        objective="Answer it",
        max_steps=12,
        max_parallel_tool_calls=4,
        budget={},
        observations={"mode": "answer"},
        started_at=datetime.now(tz=UTC),
    )
    setup = EngineSetup(
        engine=AgentRuntimeEngine.tool_loop,
        fallback_reason=None,
        provider_key="openai",
        model="m",
        tool_names=("answer_from_context",),
    )
    for sequence, status, outputs in (
        (0, AgentStepStatus.completed.value, setup.planning_outputs()),
        (1, AgentStepStatus.completed.value, {"response": "Old answer"}),
        (2, AgentStepStatus.running.value, {}),
    ):
        await repository.create_agent_step(
            db_session,
            agent_run_id=run.id,
            organization_id=org.id,
            user_id=user.id,
            sequence=sequence,
            step_name="plan" if sequence == 0 else f"tool_loop_{sequence}",
            status=status,
            inputs={"tool_name": "answer_from_context"} if sequence else {"objective": "x"},
            outputs=outputs,
            started_at=datetime.now(tz=UTC),
        )

    async def _checkpoint() -> None:
        return None

    principal = AuthenticatedPrincipal(
        user_id=str(user.id),
        organization_id=str(org.id),
        email=None,
        roles=["viewer"],
        auth_provider="app",
    )
    result = await runtime.execute_queued(
        session=db_session,
        principal=principal,
        run=run,
        request=AgentRuntimeRequest(objective="Answer it", question="q"),
        request_id=None,
        checkpoint=_checkpoint,
        events=NullRunEvents(),
    )

    assert result.status == AgentRunStatus.completed.value
    assert result.outcome is not None
    assert result.outcome.answer == "Fresh answer"
    steps = await repository.list_agent_steps(
        db_session, agent_run_id=run.id, organization_id=org.id
    )
    by_sequence = {step.sequence: step for step in steps}
    assert by_sequence[2].status == AgentStepStatus.failed.value
    assert by_sequence[2].error_details_json == {"code": "interrupted"}
    assert by_sequence[3].status == AgentStepStatus.completed.value
    assert len(requests) == 2
