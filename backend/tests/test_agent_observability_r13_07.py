"""Audit and observability of agent runs: ledger, usage event, trace, metrics (R13-07)."""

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
    tool_calls,
    tool_loop_mode,  # noqa: F401  (fixture)
)
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import langfuse_tracer
from app.core.config import settings
from app.core.metrics_agent_runs import AGENT_BUDGET_EXHAUSTED_TOTAL, AGENT_STEPS_TOTAL
from app.domains.agents.repositories import AgentRunRepository
from app.models.usage import AuditLog, UsageEvent

pytestmark = pytest.mark.usefixtures("tool_loop_mode")


@pytest.fixture(autouse=True)
def _metrics_on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "metrics_enabled", True)


DOC_A = "11111111-1111-1111-1111-111111111111"


class _Span:
    def __init__(self, kind: str, kwargs: dict[str, Any], sink: list[tuple[str, dict[str, Any]]]):
        sink.append((kind, kwargs))

    def end(self) -> None:
        return None


class _Trace:
    def __init__(self, sink: list[tuple[str, dict[str, Any]]]) -> None:
        self.sink = sink

    def span(self, **kwargs: Any) -> _Span:
        return _Span("span", kwargs, self.sink)

    def generation(self, **kwargs: Any) -> _Span:
        return _Span("generation", kwargs, self.sink)


class _Client:
    def __init__(self) -> None:
        self.sink: list[tuple[str, dict[str, Any]]] = []
        self.traces: list[dict[str, Any]] = []

    def trace(self, **kwargs: Any) -> _Trace:
        self.traces.append(kwargs)
        return _Trace(self.sink)


def _metric(counter: Any, **labels: str) -> float:
    return float(counter.labels(**labels)._value.get())


class _Events:
    def __init__(self) -> None:
        self.items: list[tuple[str, dict[str, Any]]] = []

    async def emit(self, event: str, payload: dict[str, Any]) -> None:
        self.items.append((event, payload))


async def _run(
    db_session: AsyncSession,
    org: UUID,
    user: UUID,
    provider: ScriptedProvider,
    events: _Events | None = None,
    **kwargs: Any,
) -> Any:
    sink = events if events is not None else _Events()
    return await loop_runtime(provider).execute(
        session=db_session,
        principal=principal(user, org),
        request=loop_request(**kwargs),
        request_id="req-obs",
        events_factory=lambda _run_id: sink,
    )


@pytest.mark.asyncio
async def test_ledger_usage_event_trace_audit_and_metrics_cover_every_step(
    db_session: AsyncSession,
    subjects: tuple[UUID, UUID, UUID],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    org, user, org_b = subjects
    client = _Client()
    monkeypatch.setattr(langfuse_tracer, "platform_client", lambda: client)
    monkeypatch.setattr(settings, "langfuse_trace_model_calls", True)
    monkeypatch.setattr(settings, "langfuse_sample_rate", 1.0)
    model_steps = _metric(AGENT_STEPS_TOTAL, kind="model")
    tool_steps = _metric(AGENT_STEPS_TOTAL, kind="tool")
    provider = ScriptedProvider(
        [
            tool_calls(("search_documents", {"query": "policy"})),
            tool_calls(("answer_from_context", {"question": "What?", "document_ids": [DOC_A]})),
            final(),
        ]
    )

    events = _Events()
    result = await _run(db_session, org, user, provider, events)

    model_events = [payload for name, payload in events.items if name == "agent.model.completed"]
    assert [payload["sequence"] for payload in model_events] == [1, 2, 3]
    assert model_events[0]["stop_reason"] == "tool_use"
    assert model_events[0]["input_tokens"] == 100 and model_events[0]["tool_calls_requested"] == 1
    run = await AgentRunRepository().get_agent_run(
        db_session, agent_run_id=UUID(result.run_id), organization_id=org
    )
    assert run is not None and run.usage_ledger_json is not None
    entries = run.usage_ledger_json["entries"]
    kinds = [entry["kind"] for entry in entries]
    assert kinds.count("model") == 3 and kinds.count("tool") == 2
    assert sum(entry["total_tokens"] for entry in entries) == result.total_tokens
    assert all(entry["model"] == "gpt-test" for entry in entries if entry["kind"] == "model")
    tool_entry = next(entry for entry in entries if entry["name"] == "answer_from_context")
    assert tool_entry["outcome"] == "success" and tool_entry["result_bytes"] > 0
    assert tool_entry["cache_hit"] is False
    assert run.usage_ledger_json["usage_recorded"] == len(entries)
    assert _metric(AGENT_STEPS_TOTAL, kind="model") == model_steps + 3
    assert _metric(AGENT_STEPS_TOTAL, kind="tool") == tool_steps + 2

    events = (
        (
            await db_session.execute(
                select(UsageEvent).where(
                    UsageEvent.organization_id == org, UsageEvent.event_type == "agent.runtime"
                )
            )
        )
        .scalars()
        .all()
    )
    assert len(events) == 1
    event = events[0]
    assert event.model_name == "gpt-test"
    assert (event.input_tokens or 0) + (event.output_tokens or 0) == result.total_tokens
    assert event.metadata_json["usage_steps"] == len(entries)
    assert await _usage_events_of(db_session, org_b) == []

    audits = (
        (
            await db_session.execute(
                select(AuditLog).where(
                    AuditLog.organization_id == org,
                    AuditLog.action == "agent.tool_call.succeeded",
                )
            )
        )
        .scalars()
        .all()
    )
    assert len(audits) == 2
    assert all("approval_id" in audit.metadata_json for audit in audits)

    assert len(client.traces) == 1
    trace = client.traces[0]
    assert trace["name"] == "agent.run"
    assert trace["metadata"]["run_id"] == result.run_id
    assert trace["user_id"] == langfuse_tracer.hash_user_id(str(user))
    kinds_sent = [kind for kind, _ in client.sink]
    assert kinds_sent.count("generation") == 4 and kinds_sent.count("span") == 2
    dump = repr(client.traces) + repr(client.sink)
    assert "policy" not in dump and "What?" not in dump and "Grounded" not in dump


async def _usage_events_of(db_session: AsyncSession, org: UUID) -> list[Any]:
    rows = await db_session.execute(select(UsageEvent).where(UsageEvent.organization_id == org))
    return list(rows.scalars().all())


@pytest.mark.asyncio
async def test_budget_stop_is_counted_by_kind(
    db_session: AsyncSession,
    subjects: tuple[UUID, UUID, UUID],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    org, user, _ = subjects
    monkeypatch.setattr(settings, "langfuse_trace_model_calls", False)
    before = _metric(AGENT_BUDGET_EXHAUSTED_TOTAL, kind="steps")
    monkeypatch.setattr(settings, "agent_max_steps", 1)
    provider = ScriptedProvider(
        [tool_calls(("search_documents", {"query": "a"})), final()],
    )

    result = await _run(db_session, org, user, provider)

    assert result.status == "failed"
    assert _metric(AGENT_BUDGET_EXHAUSTED_TOTAL, kind="steps") == before + 1
