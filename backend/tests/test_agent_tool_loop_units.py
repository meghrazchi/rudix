"""Units of the ``tool_loop`` engine: schemas, call checks, setup, and budgets (R13-01)."""

from __future__ import annotations

import json
from decimal import Decimal
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import pytest

from app.auth.models import AuthenticatedPrincipal
from app.core.config import settings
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
from app.domains.agents.services import ToolRegistry
from app.domains.agents.services import tool_loop as tool_loop_module
from app.domains.agents.services import tool_loop_setup as loop_setup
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
from app.domains.agents.services.tool_loop_setup import (
    EngineSetup,
    prefix_cache_key,
    provider_tools,
    resolve_engine,
)
from app.domains.agents.services.tool_selector import LOOP_TOOL_NAMES
from app.domains.ai.providers.context import ProviderContext
from app.domains.ai.providers.protocols import (
    ProviderToolCall,
)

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
    for name in LOOP_TOOL_NAMES:
        schema = input_schema_for(name)
        assert schema is not None
        assert schema["type"] == "object"
        assert schema["additionalProperties"] is False
    assert input_schema_for("documents.delete") is None
    assert set(TOOL_INPUT_SCHEMAS) == set(LOOP_TOOL_NAMES)


# --- call checks -------------------------------------------------------------------------


ORG_A = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
ORG_B = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
USER_A = "cccccccc-cccc-4ccc-8ccc-cccccccccccc"
USER_B = "dddddddd-dddd-4ddd-8ddd-dddddddddddd"


def _check(name: str, arguments: str, org: str = ORG_A) -> Any:
    return check_tool_call(
        ProviderToolCall(id="c1", name=name, arguments=arguments),
        schemas=TOOL_INPUT_SCHEMAS,
        organization_id=org,
        user_id=USER_A,
    )


def test_check_tool_call_outcomes() -> None:
    valid = _check("search_documents", json.dumps({"query": "x", "organization_id": ORG_A.upper()}))
    assert valid.is_valid and valid.arguments == {"query": "x"}
    assert not valid.is_cross_organization
    unhyphenated = _check("search_documents", json.dumps({"query": "x", "org_id": UUID(ORG_A).hex}))
    assert unhyphenated.is_valid and unhyphenated.arguments == {"query": "x"}

    assert _check("search_documents", "").arguments == {}
    assert _check("search_documents", "[1]").error.code is ToolErrorCode.validation_failed
    assert _check("search_documents", "{bad").error.code is ToolErrorCode.validation_failed
    assert _check("nope", "{}").error.code is ToolErrorCode.tool_unavailable

    nested = _check(
        "compare_documents",
        json.dumps({"document_ids": [DOC, DOC], "filters": [{"tenant_id": ORG_B}]}),
    )
    assert nested.is_cross_organization
    deep = _check("search_documents", json.dumps({"query": {"org_id": ORG_B}}))
    assert deep.is_cross_organization


@pytest.mark.parametrize(
    "value", [None, "", "  ", True, 7, {"id": ORG_A}, [ORG_A], "Acme Corp", "org-b"]
)
def test_malformed_organization_argument_is_a_validation_error(value: Any) -> None:
    checked = _check("search_documents", json.dumps({"query": "x", "organization": value}))
    assert checked.error is not None
    assert checked.error.code is ToolErrorCode.validation_failed
    assert not checked.is_cross_organization
    assert ORG_A not in checked.error.safe_message
    assert "Acme" not in checked.error.safe_message


def test_another_organizations_uuid_is_a_cross_organization_attempt() -> None:
    checked = _check("search_documents", json.dumps({"query": "x", "organization": ORG_B}))
    assert checked.is_cross_organization
    assert checked.error is not None
    assert ORG_B not in checked.error.safe_message


def test_cross_organization_wins_over_a_malformed_organization_argument() -> None:
    nested = _check(
        "search_documents",
        json.dumps({"query": "x", "organization": {"organization_id": ORG_B}}),
    )
    assert nested.is_cross_organization
    sibling = _check(
        "compare_documents",
        json.dumps(
            {
                "document_ids": [DOC, DOC],
                "org_id": None,
                "organization": "Acme Corp",
                "filters": [{"tenant_id": None}, {"tenant_id": ORG_B}],
            }
        ),
    )
    assert sibling.is_cross_organization


def test_user_identifiers_are_supplied_by_the_platform() -> None:
    own = _check("search_documents", json.dumps({"query": "x", "user_id": USER_A.upper()}))
    assert own.is_valid and own.arguments == {"query": "x"}
    other = _check("search_documents", json.dumps({"query": "x", "actor_id": USER_B}))
    assert other.is_cross_organization
    assert other.error is not None
    assert other.error.safe_message == "Tool calls cannot act for another user."
    assert USER_B not in other.error.safe_message
    nested = _check("search_documents", json.dumps({"query": {"on_behalf_of_user_id": USER_B}}))
    assert nested.is_cross_organization
    for value in (None, "someone@example.com", 3):
        malformed = _check("search_documents", json.dumps({"query": "x", "principal_id": value}))
        assert malformed.error is not None
        assert malformed.error.code is ToolErrorCode.validation_failed
        assert "example.com" not in malformed.error.safe_message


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


def test_provider_tools_skip_unknown_tools_and_tools_without_a_schema() -> None:
    registry = ToolRegistry()
    registry.register_tool(spec=_spec("search_documents"), handler=_handler)
    registry.register_tool(spec=_spec("evaluations_run"), handler=_handler)  # no schema

    tools = provider_tools(registry, ("search_documents", "evaluations_run", "unknown_tool"))
    assert [tool.name for tool in tools] == ["search_documents"]
    assert tools[0].description == "Tool search_documents for selection tests."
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
        question_class="lookup",
        excluded_tools={"read_chunks": "org_disabled"},
    )
    assert EngineSetup.from_planning_outputs(setup.planning_outputs()) == setup
    bare = EngineSetup.from_planning_outputs(
        {"tools": "x", "provider_key": 3, "question_class": 1, "excluded_tools": []}
    )
    assert bare.tool_names == ()
    assert bare.question_class is None and bare.excluded_tools == {}
    assert bare.provider_key is None
    assert bare.temperature is None and bare.max_tokens is None
    assert EngineSetup().observations() == {
        "runtime_engine": "plan",
        "runtime_engine_fallback": "not_requested",
    }


async def _no_overrides(self: Any, session: Any, *, organization_id: UUID) -> dict[str, Any]:
    del self, session, organization_id
    return {}


@pytest.mark.asyncio
async def test_resolve_engine_uses_the_agentic_profile(monkeypatch: pytest.MonkeyPatch) -> None:
    request = AgentRuntimeRequest(objective="What does the policy say?")
    plan_setup = await resolve_engine(
        SimpleNamespace(),  # type: ignore[arg-type]
        session=None,  # type: ignore[arg-type]
        organization_id=uuid4(),
        principal=_principal(uuid4()),
        request=request,
    )
    assert plan_setup == EngineSetup()
    monkeypatch.setattr(settings, "agent_runtime_mode", "tool_loop")
    # No relations, no flag to look up in the (missing) session.
    monkeypatch.setattr(settings, "document_relations_enabled", False)
    profile = SimpleNamespace(
        provider_type="openai", base_model="gpt-x", temperature=None, max_tokens=256
    )
    seen: dict[str, Any] = {}

    async def _profile(session: Any, *, organization_id: UUID, task_type: Any) -> Any:
        seen["task_type"] = task_type
        return profile

    monkeypatch.setattr(loop_setup, "resolve_task_profile_cached", _profile)
    monkeypatch.setattr(loop_setup.AgentToolPolicyRepository, "overrides_cached", _no_overrides)
    registry = ToolRegistry()
    registry.register_tool(spec=_spec("search_documents"), handler=_handler)
    rt = SimpleNamespace(_registry=registry)
    org = uuid4()

    setup = await resolve_engine(
        rt,  # type: ignore[arg-type]
        session=None,  # type: ignore[arg-type]
        organization_id=org,
        principal=_principal(org),
        request=request,
    )
    assert setup.is_tool_loop
    assert setup.tool_names == ("search_documents",)
    assert setup.question_class == "lookup"
    assert setup.model == "gpt-x" and setup.max_tokens == 256
    assert seen["task_type"].value == "agentic"

    setup = await resolve_engine(
        rt,  # type: ignore[arg-type]
        session=None,  # type: ignore[arg-type]
        organization_id=org,
        principal=_principal(org, role="member"),
        request=request,
    )
    assert setup.fallback_reason == loop_setup.FALLBACK_NO_TOOLS
    assert setup.excluded_tools["search_documents"] == "role"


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
