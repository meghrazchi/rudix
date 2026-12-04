"""Identity and surface guards of the tool executor (R13-05)."""

from __future__ import annotations

from typing import Any
from uuid import uuid4

import pytest

from app.auth.errors import AuthorizationError
from app.auth.models import AuthenticatedPrincipal
from app.domains.agents.schemas import (
    ToolCall,
    ToolEffectPolicy,
    ToolErrorCode,
    ToolSpec,
    ToolSurface,
)
from app.domains.agents.services import AgentToolExecutor, ToolRegistry
from app.domains.agents.services.tool_argument_guard import (
    ensure_call_context,
    identity_problem,
    without_identity_keys,
)

ORG = str(uuid4())
USER = str(uuid4())


def _spec(**values: Any) -> ToolSpec:
    fields: dict[str, Any] = {
        "name": "documents.reindex",
        "description": "Queue a reindex for guard tests.",
        "capability": "documents.reindex",
        "effect_policy": ToolEffectPolicy.side_effect,
        "required_roles": ["viewer"],
        "surfaces": [ToolSurface.api, ToolSurface.mcp],
    }
    fields.update(values)
    return ToolSpec(**fields)


def _call(**values: Any) -> ToolCall:
    fields: dict[str, Any] = {
        "run_id": str(uuid4()),
        "tool_name": "documents.reindex",
        "organization_id": ORG,
        "user_id": USER,
        "idempotency_key": "idem-key-123",
    }
    fields.update(values)
    return ToolCall(**fields)


def _principal(user_id: str = USER) -> AuthenticatedPrincipal:
    return AuthenticatedPrincipal(
        user_id=user_id, organization_id=ORG, roles=["viewer"], auth_provider="app"
    )


def test_the_call_user_must_be_the_principal() -> None:
    spec = _spec()
    ensure_call_context(spec, _call(user_id=USER.upper()), _principal())
    with pytest.raises(AuthorizationError, match="user does not match"):
        ensure_call_context(spec, _call(user_id=str(uuid4())), _principal())
    # Non-UUID identities (service principals) compare as strings.
    ensure_call_context(spec, _call(user_id="svc-reporter"), _principal("svc-reporter"))
    with pytest.raises(AuthorizationError, match="user does not match"):
        ensure_call_context(spec, _call(user_id="svc-reporter"), _principal("svc-other"))
    principal_without_user = _principal().model_copy(update={"user_id": None})
    with pytest.raises(AuthorizationError, match="user does not match"):
        ensure_call_context(spec, _call(), principal_without_user)


def test_surface_and_mcp_side_effect_rules() -> None:
    api_only = _spec(surfaces=[ToolSurface.api])
    with pytest.raises(AuthorizationError, match="not exposed on this surface"):
        ensure_call_context(api_only, _call(surface=ToolSurface.mcp), _principal())
    with pytest.raises(AuthorizationError, match="not exposed through MCP"):
        ensure_call_context(_spec(), _call(surface=ToolSurface.mcp), _principal())
    approved = _spec(mcp_side_effect_approved=True)
    ensure_call_context(approved, _call(surface=ToolSurface.mcp), _principal())
    read_only = _spec(effect_policy=ToolEffectPolicy.read_only)
    ensure_call_context(read_only, _call(surface=ToolSurface.mcp), _principal())


def test_identity_helpers() -> None:
    assert identity_problem("text", organization_id=ORG, user_id=USER) is None
    assert identity_problem([{"org_id": ORG}], organization_id=ORG, user_id=USER) is None
    assert without_identity_keys({"Organization_ID": ORG, "user_id": USER, "q": 1}) == {"q": 1}


@pytest.mark.asyncio
async def test_executor_refuses_side_effects_through_mcp_with_a_safe_error() -> None:
    ran: list[ToolCall] = []

    def _handler(call: ToolCall, principal: AuthenticatedPrincipal) -> dict[str, Any]:
        del principal
        ran.append(call)
        return {}

    registry = ToolRegistry()
    registry.register_tool(spec=_spec(), handler=_handler)
    result = await AgentToolExecutor(registry=registry).execute(
        session=None, call=_call(surface=ToolSurface.mcp), principal=_principal()
    )
    assert result.error is not None
    assert result.error.code is ToolErrorCode.authorization_failed
    assert result.error.safe_message == "Tool call is not authorized."
    assert ran == []
