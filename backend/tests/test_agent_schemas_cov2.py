"""Coverage round 2: validation branches of the agent tool, policy and runtime schemas."""

from __future__ import annotations

from typing import Any

import pytest
from pydantic import ValidationError

from app.auth.errors import AuthorizationError
from app.auth.models import AuthenticatedPrincipal
from app.domains.agents.schemas import (
    ToolCall,
    ToolEffectPolicy,
    ToolRedactionPolicy,
    ToolSpec,
    authorize_tool_call,
)
from app.domains.agents.schemas.agent_policy import OrgToolPolicyOverride, ToolPolicyUpsertRequest
from app.domains.agents.schemas.runtime import AgentRuntimeRequest


def _spec(**overrides: Any) -> ToolSpec:
    data: dict[str, Any] = {
        "name": "documents.get",
        "description": "Read a document metadata payload.",
        "capability": "documents.read",
        "effect_policy": ToolEffectPolicy.read_only,
    }
    data.update(overrides)
    return ToolSpec(**data)


def _call(**overrides: Any) -> ToolCall:
    data: dict[str, Any] = {
        "run_id": "run-1",
        "tool_name": "documents.get",
        "organization_id": "org-1",
        "user_id": "user-1",
    }
    data.update(overrides)
    return ToolCall(**data)


def _principal(organization_id: str | None = "org-1") -> AuthenticatedPrincipal:
    return AuthenticatedPrincipal.model_construct(
        user_id="user-1",
        organization_id=organization_id,
        email="u@example.com",
        roles=["viewer"],
        auth_provider="app",
    )


def _error_text(exc: pytest.ExceptionInfo[ValidationError]) -> str:
    return " ".join(str(err["msg"]) for err in exc.value.errors())


def test_redaction_policy_rejects_blank_keys_and_normalises_others() -> None:
    assert ToolRedactionPolicy(input_keys=[" API-Key "]).input_keys == ["api_key"]
    with pytest.raises(ValidationError) as exc:
        ToolRedactionPolicy(output_keys=["   "])
    assert "redaction keys must not be blank" in _error_text(exc)


def test_tool_spec_role_validation() -> None:
    assert _spec(required_roles=["Viewer", "viewer", " member "]).required_roles == [
        "viewer",
        "member",
    ]
    with pytest.raises(ValidationError) as exc:
        _spec(required_roles=["wizard"])
    assert "unsupported role: wizard" in _error_text(exc)
    with pytest.raises(ValidationError) as exc:
        _spec(required_roles=[])
    assert "required_roles must contain at least one role" in _error_text(exc)


def test_tool_spec_surfaces_must_not_be_empty_and_are_deduplicated() -> None:
    with pytest.raises(ValidationError) as exc:
        _spec(surfaces=[])
    assert "surfaces must not be empty" in _error_text(exc)
    assert [s.value for s in _spec(surfaces=["mcp", "mcp"]).surfaces] == ["mcp"]


def test_tool_call_rejects_blank_required_and_optional_strings() -> None:
    with pytest.raises(ValidationError) as exc:
        _call(run_id="     ")
    assert "value must not be blank" in _error_text(exc)
    with pytest.raises(ValidationError) as exc:
        _call(idempotency_key="        ")
    assert "idempotency_key must not be blank" in _error_text(exc)
    assert _call(idempotency_key="  key-12345  ").idempotency_key == "key-12345"
    assert _call(idempotency_key=None).idempotency_key is None


def test_authorize_rejects_effect_policy_mismatch() -> None:
    call = _call(requested_effect_policy=ToolEffectPolicy.side_effect)
    with pytest.raises(ValueError, match="Requested effect policy does not match"):
        authorize_tool_call(_spec(), call, _principal())


def test_authorize_requires_organization_context_for_scoped_tools() -> None:
    with pytest.raises(AuthorizationError, match="No active organization context"):
        authorize_tool_call(_spec(), _call(), _principal(organization_id=None))
    # An org-agnostic tool does not need an organization on the principal.
    authorize_tool_call(_spec(organization_scoped=False), _call(), _principal(None))


def test_policy_schemas_validate_roles() -> None:
    for model_cls, extra in (
        (ToolPolicyUpsertRequest, {}),
        (OrgToolPolicyOverride, {"tool_name": "documents.get"}),
    ):
        ok = model_cls(required_roles=[" Admin ", "admin", "viewer"], **extra)
        assert ok.required_roles == ["admin", "viewer"]
        assert model_cls(required_roles=None, **extra).required_roles is None
        with pytest.raises(ValidationError) as exc:
            model_cls(required_roles=["root"], **extra)
        assert "unsupported role: root" in _error_text(exc)
        with pytest.raises(ValidationError) as exc:
            model_cls(required_roles=[], **extra)
        assert "required_roles must not be empty" in _error_text(exc)


def test_runtime_request_normalisation() -> None:
    with pytest.raises(ValidationError) as exc:
        AgentRuntimeRequest(objective="     ")
    assert "objective must not be blank" in _error_text(exc)
    assert AgentRuntimeRequest(objective="abc", question=None).question is None
    request = AgentRuntimeRequest(
        objective="  summarise  ",
        question="  ",
        document_query=" q ",
        document_ids=[" d1 ", "", "d1", "d2"],
        approval_ids={"tool.a": " ap-1 ", " ": "x", "tool.b": "  "},
    )
    assert request.objective == "summarise"
    assert request.question is None and request.document_query == "q"
    assert request.document_ids == ["d1", "d2"]
    assert request.approval_ids == {"tool.a": "ap-1"}
