"""What a ``tool_loop`` run sends of its history: lean results, cache breakpoints, and the
organization's token profile."""

from __future__ import annotations

from typing import Any
from uuid import UUID

import pytest
from agent_tool_loop_support import (
    ScriptedProvider,
    final,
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

from app.core import token_profile
from app.core.config import settings
from app.domains.agents.schemas import AgentBudgetConfig
from app.domains.agents.services.tool_loop_context import loop_cache_hints
from app.domains.ai.providers.protocols import ChatMessage
from app.domains.model_provider.services import token_profile_service
from app.models.enums import AgentRunStatus
from app.models.model_provider_settings import OrgModelProviderSettings

pytestmark = [pytest.mark.asyncio, pytest.mark.usefixtures("tool_loop_mode")]


async def _loop(
    db: AsyncSession, subjects: tuple[UUID, UUID, UUID]
) -> tuple[Any, ScriptedProvider]:
    org, user, _ = subjects
    provider = ScriptedProvider(
        [
            tool_calls(("answer_from_context", {"question": "What does the policy say?"})),
            tool_calls(("search_documents", {"query": "policy"})),
            final(),
        ]
    )
    result = await loop_runtime(provider).execute(
        session=db, principal=principal(user, org), request=loop_request(), request_id="t"
    )
    assert result.status == AgentRunStatus.completed.value
    return result, provider


def _hints(provider: ScriptedProvider) -> list[list[tuple[str, int | None]]]:
    return [[(h.target, h.message_index) for h in r.cache_hints] for r in provider.requests[:3]]


async def test_each_call_marks_the_history_the_next_one_repeats(
    db_session: AsyncSession, subjects: tuple[UUID, UUID, UUID]
) -> None:
    _, provider = await _loop(db_session, subjects)
    assert _hints(provider) == [
        [("system", None), ("message", 0)],
        [("system", None), ("message", 2)],
        [("system", None), ("message", 4)],
    ]
    # The marked part really is what the next call starts with.
    for before, after in zip(provider.requests[:2], provider.requests[1:3], strict=True):
        assert after.messages[: len(before.messages)] == before.messages


async def test_the_last_call_of_the_step_budget_marks_no_history() -> None:
    """Nothing reads what the last possible call would write."""
    messages = [ChatMessage(role="user", content="task")]
    assert [hint.target for hint in loop_cache_hints(messages)] == ["system", "message"]
    assert [hint.target for hint in loop_cache_hints(messages, last_call=True)] == ["system"]


async def test_the_step_budget_tells_the_last_call(
    db_session: AsyncSession, subjects: tuple[UUID, UUID, UUID]
) -> None:
    org, user, _ = subjects
    provider = ScriptedProvider(
        [
            tool_calls(("answer_from_context", {"question": "What does the policy say?"})),
            tool_calls(("search_documents", {"query": "policy"})),
        ]
    )
    request = loop_request(budget=AgentBudgetConfig(max_steps=2))
    await loop_runtime(provider).execute(
        session=db_session, principal=principal(user, org), request=request, request_id="t"
    )
    assert [[h.target for h in r.cache_hints] for r in provider.requests[:2]] == [
        ["system", "message"],
        ["system"],
    ]


async def test_the_breakpoint_can_be_switched_off(
    db_session: AsyncSession,
    subjects: tuple[UUID, UUID, UUID],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "agent_history_cache_hint_enabled", False)
    _, provider = await _loop(db_session, subjects)
    assert _hints(provider) == [[("system", None)]] * 3


async def test_lean_results_change_what_the_model_reads_not_what_is_kept(
    db_session: AsyncSession,
    subjects: tuple[UUID, UUID, UUID],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, whole = await _loop(db_session, subjects)
    assert "debug" in tool_payload(whole.requests[1].messages[-1])
    monkeypatch.setattr(settings, "agent_lean_tool_results_enabled", True)
    result, lean = await _loop(db_session, subjects)
    shown = tool_payload(lean.requests[1].messages[-1])
    assert "debug" not in shown
    assert shown["citations"] == tool_payload(whole.requests[1].messages[-1])["citations"]
    assert result.outcome.citations
    # The tool's own usage still counts, and the stored step keeps the whole output.
    assert result.total_tokens == 315
    steps = await run_steps(db_session, result.run_id, subjects[0])
    assert any("debug" in str(step.outputs_json) for step in steps)


@pytest.mark.isolation
async def test_a_run_uses_its_own_organizations_profile_only(
    db_session: AsyncSession,
    subjects: tuple[UUID, UUID, UUID],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    org, _, other = subjects
    monkeypatch.setattr(token_profile, "explicit_settings", lambda: frozenset())
    db_session.add(OrgModelProviderSettings(organization_id=other, token_profile="economy"))
    await db_session.flush()
    _, provider = await _loop(db_session, subjects)
    assert "debug" in tool_payload(provider.requests[1].messages[-1])

    db_session.add(OrgModelProviderSettings(organization_id=org, token_profile="economy"))
    await db_session.flush()
    assert await token_profile_service.organization_token_profile(db_session, org) == "economy"
    _, provider = await _loop(db_session, subjects)
    assert "debug" not in tool_payload(provider.requests[1].messages[-1])
