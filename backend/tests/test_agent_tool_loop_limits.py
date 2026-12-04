"""``tool_loop`` limits, cancellation, approval, and the ``plan`` fallback (R13-01)."""

from __future__ import annotations

import asyncio
from decimal import Decimal
from typing import Any
from uuid import UUID

import pytest
from agent_tool_loop_support import (
    ScriptedProvider,
    final,
    loop_registry,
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

from app.auth.errors import AuthorizationError
from app.core.config import settings
from app.domains.agents.repositories import AgentRunRepository
from app.domains.agents.schemas import AgentBudgetConfig
from app.models.enums import AgentRunStatus, AgentStepStatus

pytestmark = pytest.mark.usefixtures("tool_loop_mode")


@pytest.mark.asyncio
async def test_step_limit_without_grounded_output_fails(
    db_session: AsyncSession, subjects: tuple[UUID, UUID, UUID]
) -> None:
    org, user, _ = subjects
    provider = ScriptedProvider([tool_calls(("search_documents", {})) for _ in range(3)])
    result = await loop_runtime(provider).execute(
        session=db_session,
        principal=principal(user, org),
        request=loop_request(budget=AgentBudgetConfig(max_steps=2)),
    )
    assert result.status == AgentRunStatus.failed.value
    assert result.error is not None
    assert result.error.code == "budget_exceeded"
    assert result.error.message == "Step budget exceeded"
    assert result.error.details == {"budget": "steps"}
    assert len(provider.requests) == 2


@pytest.mark.asyncio
async def test_step_limit_with_grounded_output_completes_with_budget_reached(
    db_session: AsyncSession, subjects: tuple[UUID, UUID, UUID]
) -> None:
    org, user, _ = subjects
    provider = ScriptedProvider(
        [
            tool_calls(("answer_from_context", {"question": "What?"})),
            tool_calls(("search_documents", {})),
        ]
    )
    result = await loop_runtime(provider).execute(
        session=db_session,
        principal=principal(user, org),
        request=loop_request(budget=AgentBudgetConfig(max_steps=2)),
    )
    assert result.status == AgentRunStatus.completed.value
    assert result.outcome is not None
    assert result.outcome.budget_reached == "steps"
    assert result.outcome.answer == "Grounded answer"


@pytest.mark.asyncio
async def test_token_and_cost_limits_are_checked_before_the_model_call(
    db_session: AsyncSession, subjects: tuple[UUID, UUID, UUID]
) -> None:
    org, user, _ = subjects
    provider = ScriptedProvider([final()])
    result = await loop_runtime(provider).execute(
        session=db_session,
        principal=principal(user, org),
        request=loop_request(budget=AgentBudgetConfig(max_total_tokens=50)),
    )
    assert result.status == AgentRunStatus.failed.value
    assert result.error is not None
    assert result.error.details == {"budget": "tokens"}
    assert provider.requests == []

    result = await loop_runtime(provider).execute(
        session=db_session,
        principal=principal(user, org),
        request=loop_request(budget=AgentBudgetConfig(max_total_cost_usd=Decimal("0"))),
    )
    assert result.error is not None
    assert result.error.message == "Cost budget exceeded"
    assert provider.requests == []


@pytest.mark.asyncio
async def test_tool_call_budget_stops_the_run(
    db_session: AsyncSession, subjects: tuple[UUID, UUID, UUID]
) -> None:
    org, user, _ = subjects
    provider = ScriptedProvider(
        [tool_calls(("answer_from_context", {"question": "What?"}), ("search_documents", {}))]
    )
    result = await loop_runtime(provider).execute(
        session=db_session,
        principal=principal(user, org),
        request=loop_request(budget=AgentBudgetConfig(max_tool_calls=1)),
    )
    assert result.status == AgentRunStatus.completed.value
    assert result.outcome is not None
    assert result.outcome.budget_reached == "tool_calls"


@pytest.mark.asyncio
async def test_provider_error_fails_with_a_safe_message(
    db_session: AsyncSession, subjects: tuple[UUID, UUID, UUID]
) -> None:
    org, user, _ = subjects
    provider = ScriptedProvider([RuntimeError("api_key=sk-secret leaked")])
    result = await loop_runtime(provider).execute(
        session=db_session, principal=principal(user, org), request=loop_request()
    )
    assert result.status == AgentRunStatus.failed.value
    assert result.error is not None
    assert result.error.code == "provider_error"
    assert "sk-secret" not in result.model_dump_json()
    assert result.error.details == {}


class _HangingProvider(ScriptedProvider):
    async def complete(self, request: Any) -> Any:
        self.requests.append(request)
        await asyncio.sleep(30)
        raise AssertionError("unreachable")  # pragma: no cover


@pytest.mark.asyncio
async def test_model_call_outliving_the_runtime_budget_stops_the_run(
    db_session: AsyncSession, subjects: tuple[UUID, UUID, UUID]
) -> None:
    org, user, _ = subjects
    provider = _HangingProvider([])
    result = await loop_runtime(provider).execute(
        session=db_session,
        principal=principal(user, org),
        request=loop_request(budget=AgentBudgetConfig(max_runtime_ms=500)),
    )
    assert len(provider.requests) == 1
    assert result.status == AgentRunStatus.failed.value
    assert result.error is not None
    assert result.error.code == "budget_exceeded"
    assert result.error.details == {"budget": "runtime"}


@pytest.mark.asyncio
async def test_provider_timeout_inside_the_budget_is_a_provider_error(
    db_session: AsyncSession, subjects: tuple[UUID, UUID, UUID]
) -> None:
    org, user, _ = subjects
    provider = ScriptedProvider([TimeoutError("read timed out")])
    result = await loop_runtime(provider).execute(
        session=db_session, principal=principal(user, org), request=loop_request()
    )
    assert result.status == AgentRunStatus.failed.value
    assert result.error is not None
    assert result.error.code == "provider_error"


@pytest.mark.asyncio
async def test_tool_validation_error_from_the_handler_is_returned_to_the_model(
    db_session: AsyncSession, subjects: tuple[UUID, UUID, UUID]
) -> None:
    org, user, _ = subjects
    provider = ScriptedProvider(
        [tool_calls(("answer_from_context", {"question": "What?"})), final("No answer.")]
    )
    registry = loop_registry(answer_error=ValueError("document_ids must be valid"))
    result = await loop_runtime(provider, registry).execute(
        session=db_session, principal=principal(user, org), request=loop_request()
    )
    assert result.status == AgentRunStatus.completed.value
    assert result.outcome is not None
    assert result.outcome.not_found is True
    error = tool_payload(provider.requests[1].messages[-1])["error"]
    assert error["code"] == "validation_failed"
    steps = await run_steps(db_session, result.run_id, org)
    assert steps[1].status == AgentStepStatus.failed.value


@pytest.mark.asyncio
async def test_tool_authorization_error_fails_the_run_safely(
    db_session: AsyncSession, subjects: tuple[UUID, UUID, UUID]
) -> None:
    org, user, _ = subjects
    provider = ScriptedProvider([tool_calls(("answer_from_context", {"question": "What?"}))])
    registry = loop_registry(answer_error=AuthorizationError("Document not found or inaccessible"))
    result = await loop_runtime(provider, registry).execute(
        session=db_session, principal=principal(user, org), request=loop_request()
    )
    assert result.status == AgentRunStatus.failed.value
    assert result.error is not None
    assert result.error.code == "authorization_failed"


@pytest.mark.asyncio
async def test_tool_requiring_approval_pauses_the_run(
    db_session: AsyncSession,
    subjects: tuple[UUID, UUID, UUID],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Only worker runs offer approval tools (inline runs cannot resume).
    monkeypatch.setattr(settings, "agent_run_execution", "worker")
    org, user, _ = subjects
    provider = ScriptedProvider([tool_calls(("answer_from_context", {"question": "What?"}))])
    result = await loop_runtime(provider, loop_registry(answer_approval=True)).execute(
        session=db_session, principal=principal(user, org), request=loop_request()
    )
    assert result.status == AgentRunStatus.waiting_approval.value
    assert result.error is not None
    assert result.error.code == "approval_required"


@pytest.mark.asyncio
async def test_cancel_signal_stops_the_loop(
    db_session: AsyncSession, subjects: tuple[UUID, UUID, UUID]
) -> None:
    org, user, _ = subjects
    provider = ScriptedProvider([final()])
    result = await loop_runtime(provider).execute(
        session=db_session,
        principal=principal(user, org),
        request=loop_request(),
        cancel_signal=lambda: True,
    )
    assert result.status == AgentRunStatus.cancelled.value
    assert provider.requests == []


@pytest.mark.asyncio
async def test_cancel_in_persistence_stops_the_loop(
    db_session: AsyncSession, subjects: tuple[UUID, UUID, UUID]
) -> None:
    org, user, _ = subjects
    provider = ScriptedProvider([final()])
    runtime = loop_runtime(provider)

    async def _cancelled(**_: Any) -> bool:
        return True

    runtime._is_cancelled_run = _cancelled  # type: ignore[method-assign]
    result = await runtime.execute(
        session=db_session, principal=principal(user, org), request=loop_request()
    )
    assert result.status == AgentRunStatus.cancelled.value


@pytest.mark.asyncio
async def test_provider_without_native_tools_falls_back_to_plan(
    db_session: AsyncSession, subjects: tuple[UUID, UUID, UUID], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "llm_default_provider", "local")
    org, user, _ = subjects
    provider = ScriptedProvider([])
    result = await loop_runtime(provider).execute(
        session=db_session, principal=principal(user, org), request=loop_request()
    )
    assert result.status == AgentRunStatus.completed.value
    assert provider.requests == []
    run = await AgentRunRepository().get_agent_run(
        db_session, agent_run_id=UUID(result.run_id), organization_id=org
    )
    assert run is not None
    steps = await run_steps(db_session, result.run_id, org)
    assert "selections" in steps[0].outputs_json
    assert run.budget_json["max_total_tokens"] is None


@pytest.mark.asyncio
async def test_no_tool_for_the_principal_falls_back_to_plan(
    db_session: AsyncSession, subjects: tuple[UUID, UUID, UUID]
) -> None:
    org, user, _ = subjects
    provider = ScriptedProvider([])
    result = await loop_runtime(provider).execute(
        session=db_session, principal=principal(user, org, role="member"), request=loop_request()
    )
    assert provider.requests == []
    steps = await run_steps(db_session, result.run_id, org)
    assert "selections" in steps[0].outputs_json


@pytest.mark.asyncio
async def test_older_tool_results_are_compacted_before_later_model_calls(
    db_session: AsyncSession,
    subjects: tuple[UUID, UUID, UUID],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """R13-03: only the newest result stays in full; IDs of older ones survive."""
    monkeypatch.setattr(settings, "agent_history_keep_recent_results", 1)
    org, user, _ = subjects
    provider = ScriptedProvider(
        [
            tool_calls(("search_documents", {})),
            tool_calls(("search_documents", {})),
            tool_calls(("search_documents", {})),
            final(),
        ]
    )
    result = await loop_runtime(provider).execute(
        session=db_session, principal=principal(user, org), request=loop_request()
    )
    assert result.status == AgentRunStatus.completed.value
    tool_messages = [m for m in provider.requests[-1].messages if m.role == "tool"]
    assert len(tool_messages) == 3
    older = [tool_payload(m) for m in tool_messages[:-1]]
    assert all(entry["compacted"] is True and entry["items_count"] == 1 for entry in older)
    assert all(len(entry["ids"]) == 1 for entry in older)
    newest = tool_payload(tool_messages[-1])
    assert "compacted" not in newest
    assert newest["items"][0]["status"] == "indexed"
