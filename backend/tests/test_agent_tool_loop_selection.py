"""Tool set selection end to end through ``AgentRuntime.execute`` (R13-02): what the model
is offered, what the planning step stores, and org-disabled tools."""

from __future__ import annotations

import json
from typing import Any
from uuid import UUID

import pytest
from agent_tool_loop_support import (
    DOC_A,
    DOC_B,
    ScriptedProvider,
    final,
    grounded,
    loop_request,
    loop_runtime,
    loop_subjects,  # noqa: F401  (fixture)
    principal,
    run_steps,
    tool_calls,
    tool_loop_mode,  # noqa: F401  (fixture)
    tool_payload,
)
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.models import AuthenticatedPrincipal
from app.domains.agents.repositories.agent_policy import AgentToolPolicyRepository
from app.domains.agents.schemas import AgentRuntimeMode, ToolCall
from app.domains.agents.services import ToolRegistry, build_default_tool_specs
from app.domains.agents.services.tool_model_texts import MODEL_DESCRIPTIONS
from app.domains.agents.services.tool_selector import LOOP_TOOL_NAMES
from app.models.enums import AgentRunStatus

pytestmark = [pytest.mark.usefixtures("tool_loop_mode"), pytest.mark.isolation]


def _default_registry() -> ToolRegistry:
    """The default specs; every loop tool answers with a grounded output."""

    async def _handler(call: ToolCall, principal: AuthenticatedPrincipal) -> dict[str, Any]:
        del principal
        key = {"compare_documents": "comparison", "summarize_document": "summary"}
        return grounded(key.get(call.tool_name, "response"))

    registry = ToolRegistry(specs=build_default_tool_specs())
    for name in LOOP_TOOL_NAMES:
        registry.register_handler(tool_name=name, handler=_handler)
    return registry


async def _disable(db: AsyncSession, org: UUID, tool_name: str) -> None:
    await AgentToolPolicyRepository().upsert(
        db,
        organization_id=org,
        tool_name=tool_name,
        updated_by_user_id=None,
        enabled=False,
        approval_required=None,
        required_roles=None,
        max_calls_per_run=None,
        max_input_bytes=None,
        max_output_bytes=None,
        timeout_ms=None,
        max_retry_attempts=None,
    )


@pytest.mark.asyncio
async def test_lookup_run_offers_short_model_descriptions_and_stores_the_selection(
    db_session: AsyncSession, subjects: tuple[UUID, UUID, UUID]
) -> None:
    org, user, _ = subjects
    provider = ScriptedProvider([tool_calls(("answer_from_context", {"question": "q"})), final()])
    result = await loop_runtime(provider, _default_registry()).execute(
        session=db_session, principal=principal(user, org), request=loop_request()
    )

    assert result.status == AgentRunStatus.completed.value
    offered = provider.requests[0].tools
    assert [tool.name for tool in offered] == [
        "answer_from_context",
        "get_document_outline",
        "read_chunks",
        "search_documents",
    ]
    assert all(tool.description == MODEL_DESCRIPTIONS[tool.name] for tool in offered)
    planning = (await run_steps(db_session, result.run_id, org))[0].outputs_json
    assert planning["question_class"] == "lookup"
    assert planning["tools"] == [tool.name for tool in offered]
    assert planning["excluded_tools"]["get_document_detail"] == "scope"
    assert "What does the policy say" not in json.dumps(planning)


@pytest.mark.asyncio
async def test_scoped_documents_make_a_compare_run_without_discovery_tools(
    db_session: AsyncSession, subjects: tuple[UUID, UUID, UUID]
) -> None:
    org, user, _ = subjects
    provider = ScriptedProvider(
        [tool_calls(("compare_documents", {"document_ids": [DOC_A, DOC_B]})), final()]
    )
    request = loop_request(document_ids=[DOC_A, DOC_B]).model_copy(
        update={"mode": AgentRuntimeMode.auto}
    )
    result = await loop_runtime(provider, _default_registry()).execute(
        session=db_session, principal=principal(user, org), request=request
    )

    assert result.status == AgentRunStatus.completed.value
    assert result.outcome is not None and result.outcome.mode is AgentRuntimeMode.compare
    names = [tool.name for tool in provider.requests[0].tools]
    assert "compare_documents" in names and "get_document_detail" in names
    assert "search_documents" not in names and "list_documents" not in names
    planning = (await run_steps(db_session, result.run_id, org))[0].outputs_json
    assert planning["question_class"] == "compare"
    assert planning["excluded_tools"]["search_documents"] == "scope"


@pytest.mark.asyncio
async def test_an_org_disabled_tool_is_not_offered_and_cannot_be_called(
    db_session: AsyncSession, subjects: tuple[UUID, UUID, UUID]
) -> None:
    org, user, org_b = subjects
    await _disable(db_session, org, "read_chunks")
    provider = ScriptedProvider(
        [
            tool_calls(("read_chunks", {"chunk_ids": [DOC_A]})),
            tool_calls(("answer_from_context", {"question": "q"})),
            final(),
        ]
    )
    result = await loop_runtime(provider, _default_registry()).execute(
        session=db_session, principal=principal(user, org), request=loop_request()
    )

    assert result.status == AgentRunStatus.completed.value
    assert "read_chunks" not in [tool.name for tool in provider.requests[0].tools]
    tool_message = next(m for m in provider.requests[1].messages if m.role == "tool")
    assert tool_payload(tool_message)["error"]["code"] == "tool_unavailable"
    planning = (await run_steps(db_session, result.run_id, org))[0].outputs_json
    assert planning["excluded_tools"]["read_chunks"] == "org_disabled"

    # The other organization keeps the tool.
    other = ScriptedProvider([final()])
    await loop_runtime(other, _default_registry()).execute(
        session=db_session, principal=principal(user, org_b), request=loop_request()
    )
    assert "read_chunks" in [tool.name for tool in other.requests[0].tools]
