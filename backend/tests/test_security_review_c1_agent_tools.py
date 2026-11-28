"""Agent tool policy checks from the 1.0.0 security review (C1, R10-04).

- The input budget is measured on the arguments the handler receives. It used to be
  measured on the redacted copy, where content keys (``question``, ``prompt``,
  ``document_body``) are a short placeholder, so an argument of any size passed.
- The default catalogue keeps its policy invariants: side-effect tools need an idempotency
  key and stay off the MCP surface; MCP exposes read-only tools only.
"""

from __future__ import annotations

import pytest

from app.auth.models import AuthenticatedPrincipal
from app.domains.agents.schemas import (
    ToolBudget,
    ToolCall,
    ToolEffectPolicy,
    ToolSpec,
    ToolSurface,
    authorize_tool_call,
    validate_tool_call_budget,
)
from app.domains.agents.services import build_default_tool_specs
from app.mcp.tool_catalog import build_mcp_tool_bindings


def _spec(max_input_bytes: int = 1024) -> ToolSpec:
    return ToolSpec(
        name="answer_from_context",
        description="Produce a grounded answer from accessible documents.",
        capability="chat.answer",
        effect_policy=ToolEffectPolicy.read_only,
        required_roles=["viewer"],
        budget=ToolBudget(max_input_bytes=max_input_bytes),
    )


def _call(arguments: dict[str, object], *, tool_name: str = "answer_from_context") -> ToolCall:
    return ToolCall(
        run_id="run-1",
        tool_name=tool_name,
        organization_id="org-1",
        user_id="user-1",
        arguments=arguments,
    )


@pytest.mark.parametrize("key", ["question", "prompt", "document_body", "token"])
def test_a_large_redacted_argument_is_refused_by_the_input_budget(key: str) -> None:
    with pytest.raises(ValueError, match="max_input_bytes"):
        validate_tool_call_budget(_spec(), _call({key: "x" * 5000}))


def test_a_small_redacted_argument_passes_the_input_budget() -> None:
    validate_tool_call_budget(_spec(), _call({"question": "What is the leave policy?"}))


def test_default_side_effect_tools_need_idempotency_and_stay_off_mcp() -> None:
    specs = build_default_tool_specs()
    side_effect = [spec for spec in specs if spec.effect_policy is ToolEffectPolicy.side_effect]
    assert side_effect
    principal = AuthenticatedPrincipal(
        user_id="user-1",
        organization_id="org-1",
        email="owner@example.com",
        roles=["owner"],
        auth_provider="app",
    )
    for spec in side_effect:
        assert ToolSurface.mcp not in spec.surfaces, spec.name
        with pytest.raises(ValueError, match="idempotency_key"):
            authorize_tool_call(spec, _call({}, tool_name=spec.name), principal)


def test_mcp_bindings_expose_read_only_tools_only() -> None:
    bindings = build_mcp_tool_bindings(internal_specs=build_default_tool_specs())
    assert bindings
    for binding in bindings.values():
        assert binding.public_spec.effect_policy is ToolEffectPolicy.read_only
        assert ToolSurface.mcp in binding.public_spec.surfaces
