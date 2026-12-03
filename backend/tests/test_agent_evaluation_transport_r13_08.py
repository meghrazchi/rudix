"""Evaluation transport of the agent runtime (1.3.0, R13-08): side-effect tools are stubbed,
read-only tools keep their handlers, and a finished run is observed from its ledger."""

from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import pytest

from app.application.agents import evaluation_transport
from app.application.agents.evaluation_transport import (
    EVALUATION_STUB_KEY,
    default_registry,
    evaluation_registry,
    evaluation_runtime,
    observe,
)
from app.auth.models import AuthenticatedPrincipal
from app.domains.agents.schemas import (
    AgentRuntimeError,
    AgentRuntimeMode,
    AgentRuntimeOutcome,
    AgentRuntimeResult,
    ToolCall,
    ToolEffectPolicy,
    ToolSpec,
    ToolSurface,
)
from app.domains.agents.services import ToolRegistry

PRINCIPAL = AuthenticatedPrincipal(
    user_id="00000000-0000-0000-0000-000000000001",
    organization_id="00000000-0000-0000-0000-000000000002",
    roles=["admin"],
    auth_provider="evaluation",
)


def _spec(name: str, effect: ToolEffectPolicy) -> ToolSpec:
    return ToolSpec(
        name=name,
        description=f"Test tool {name} for the evaluation transport.",
        capability="documents.read",
        effect_policy=effect,
        required_roles=["admin"],
        approval_required=effect is ToolEffectPolicy.side_effect,
        surfaces=[ToolSurface.api],
    )


@pytest.mark.asyncio
async def test_side_effect_handlers_are_stubbed_and_read_only_handlers_kept() -> None:
    ran: list[str] = []

    async def real(call: ToolCall, principal: AuthenticatedPrincipal) -> dict[str, Any]:
        del principal
        ran.append(call.tool_name)
        return {"real": True}

    source = ToolRegistry()
    source.register_tool(spec=_spec("read_tool", ToolEffectPolicy.read_only), handler=real)
    source.register_tool(spec=_spec("write_tool", ToolEffectPolicy.side_effect), handler=real)
    source.register_spec(_spec("specless_tool", ToolEffectPolicy.read_only))

    registry = evaluation_registry(source)

    assert registry.get_handler("read_tool") is real
    assert registry.get_handler("specless_tool") is None
    assert registry.get_spec("write_tool") == source.get_spec("write_tool")
    handler = registry.get_handler("write_tool")
    assert handler is not None
    call = ToolCall(
        tool_name="write_tool",
        organization_id=PRINCIPAL.organization_id or "",
        user_id=PRINCIPAL.user_id,
        run_id="00000000-0000-0000-0000-000000000003",
        surface=ToolSurface.api,
    )
    stubbed = await handler(call, PRINCIPAL)  # type: ignore[misc]
    assert stubbed == {
        EVALUATION_STUB_KEY: True,
        "tool_name": "write_tool",
        "message": "Side effect not performed during evaluation.",
    }
    assert ran == []


def test_default_registry_stubs_every_production_side_effect_tool() -> None:
    production = default_registry()
    registry = evaluation_registry()
    side_effects = [
        spec.name
        for spec in production.list_specs()
        if spec.effect_policy is ToolEffectPolicy.side_effect
    ]
    assert side_effects  # documents.delete, documents.reindex, ...
    for name in side_effects:
        assert registry.get_handler(name) is not production.get_handler(name)
        assert registry.get_spec(name) == production.get_spec(name)
    runtime = evaluation_runtime()
    assert runtime._external_mcp_tool_manager.enabled is False


def test_observe_reads_the_ledger_and_the_outcome() -> None:
    result = AgentRuntimeResult(
        run_id="run-1",
        status="completed",
        steps_executed=2,
        total_tokens=120,
        total_cost_usd=Decimal("0.03"),
        outcome=AgentRuntimeOutcome(
            answer="Answer",
            mode=AgentRuntimeMode.answer,
            citations=[
                {"document_id": "d1", "chunk_id": "c1"},
                {"document_id": "d2"},
                {"chunk_id": "orphan"},
            ],
            budget_reached="tokens",
        ),
    )
    run = SimpleNamespace(
        usage_ledger_json={
            "entries": [
                {"kind": "model", "input_tokens": 50, "output_tokens": 5, "cached_tokens": 40},
                {"kind": "tool", "name": "search_documents", "input_tokens": 10},
                "not-an-entry",
                {"kind": "model", "input_tokens": 50, "output_tokens": 5},
            ]
        }
    )
    observed = observe(result, run, runtime_engine="tool_loop", latency_ms=9)  # type: ignore[arg-type]
    assert observed.tools_called == ("search_documents",)
    assert observed.steps == 2
    assert observed.input_tokens == 110
    assert observed.cached_tokens == 40
    assert observed.cost_usd == 0.03
    assert observed.citations == (("d1", "c1"), ("d2", None))
    assert observed.budget_reached == "tokens"
    assert observed.runtime_engine == "tool_loop"

    failed = AgentRuntimeResult(
        run_id="run-2",
        status="failed",
        steps_executed=1,
        error=AgentRuntimeError(code="budget_exceeded", message="Budget exceeded"),
    )
    observed_failed = observe(failed, None, latency_ms=1)
    assert observed_failed.steps == 1
    assert observed_failed.runtime_engine == "plan"
    assert observed_failed.answer == ""
    assert observed_failed.citations == ()
    assert observed_failed.error_code == "budget_exceeded"
    assert observe(failed, SimpleNamespace(usage_ledger_json=[]), latency_ms=1).steps == 1  # type: ignore[arg-type]


def test_runtime_engine_reads_the_planning_step() -> None:
    engine = evaluation_transport._runtime_engine
    plan_step = SimpleNamespace(sequence=0, outputs_json={"runtime_engine": "plan"})
    loop_step = SimpleNamespace(sequence=0, outputs_json={"runtime_engine": "tool_loop"})
    later = SimpleNamespace(sequence=1, outputs_json=None)
    assert engine([later, loop_step]) == "tool_loop"  # type: ignore[list-item]
    assert engine([plan_step, later]) == "plan"  # type: ignore[list-item]
    assert engine([]) == "plan"
