"""Units of the R13-07 observability helpers: ledger, trace, metrics, chat tool audit."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest

from app.application.chat.pipeline.stages import _tool_audit
from app.core import langfuse_org_pool, langfuse_tracer, metrics_agent_runs
from app.core.config import settings
from app.core.metrics import AGENT_TOOL_CALLS_TOTAL
from app.domains.agents.schemas import AgentRuntimeMode, ToolError, ToolErrorCode, ToolResult
from app.domains.agents.services import run_tracing, usage_ledger
from app.domains.agents.services.run_observability import failure_budget_kind, observe_run_end
from app.domains.agents.services.runtime_context import _RuntimeContext
from app.domains.agents.services.trace_model_events import model_call_events
from app.domains.chat.services.tool_orchestrator import (
    ChatToolCallRecord,
    ToolOrchestrationResult,
)


def _context() -> _RuntimeContext:
    return _RuntimeContext(mode=AgentRuntimeMode.answer, question="q", selected_document_ids=[])


def test_tool_entry_sums_embedding_model_and_rerank_tokens() -> None:
    context = _context()
    output = {
        "debug": {
            "llm_model": " gpt-x ",
            "usage": {
                "embedding_prompt_tokens": 5,
                "llm_prompt_tokens": 10,
                "llm_completion_tokens": 3,
                "rerank_prompt_tokens": 7,
                "rerank_completion_tokens": 2,
            },
        }
    }
    usage_ledger.record_tool_step(
        context,
        sequence=1,
        tool_name="t",
        outcome="success",
        duration_ms=4,
        output=output,
        total_tokens=27,
        cost_usd=Decimal("0.5"),
    )
    entry = context.ledger[0]
    assert (entry["input_tokens"], entry["output_tokens"]) == (22, 5)
    assert entry["model"] == "gpt-x" and entry["result_bytes"] > 0


def test_tool_entry_without_split_counts_total_as_input_and_bad_debug_is_ignored() -> None:
    context = _context()
    usage_ledger.record_tool_step(
        context,
        sequence=1,
        tool_name="t",
        outcome="success",
        duration_ms=1,
        output={"debug": {"usage": "bad", "llm_model": 3}},
        total_tokens=9,
    )
    usage_ledger.record_tool_step(context, sequence=2, tool_name="t", outcome="boom", duration_ms=1)
    first, second = context.ledger
    assert first["input_tokens"] == 9 and first["model"] is None
    assert second["result_bytes"] == 0 and second["outcome"] == "boom"


def test_tool_result_outcome_is_success_error_code_or_internal_error() -> None:
    context = _context()
    ok = ToolResult(call_id="call-1", tool_name="tool.a", success=True, output={"a": 1})
    denied = ToolResult(
        call_id="call-2",
        tool_name="tool.a",
        success=False,
        error=ToolError(code=ToolErrorCode.authorization_failed, safe_message="No."),
    )
    bare = ToolResult(call_id="call-3", tool_name="tool.a", success=False)
    for sequence, result in enumerate((ok, denied, bare), start=1):
        usage_ledger.record_tool_result(
            context, sequence=sequence, tool_name="tool.a", result=result
        )
    assert [entry["outcome"] for entry in context.ledger] == [
        "success",
        "authorization_failed",
        "internal_error",
    ]
    assert context.ledger[0]["result_bytes"] > 0 and context.ledger[1]["result_bytes"] == 0


def test_totals_ignore_bad_values_and_name_the_last_model() -> None:
    entries = [
        {"input_tokens": 3, "output_tokens": 1, "cost_usd": "0.2", "model": "a"},
        {"input_tokens": "x", "cached_tokens": 4, "total_tokens": 2, "cost_usd": "nope"},
        {"cost_usd": "-1", "model": "b"},
    ]
    totals = usage_ledger.totals(entries)
    assert (totals.input_tokens, totals.output_tokens, totals.cached_tokens) == (3, 1, 4)
    assert totals.total_tokens == 2 and totals.cost_usd == Decimal("0.2")
    assert totals.steps == 3 and totals.model == "b"
    assert usage_ledger.totals([]).model is None


def test_payload_restore_and_unrecorded_round_trip() -> None:
    context = _context()
    usage_ledger.record_final_answer(
        context, output={}, total_tokens=5, cost_usd=Decimal("0.1"), duration_ms=2
    )
    usage_ledger.record_model_call(
        context,
        sequence=1,
        model="m",
        input_tokens=1,
        output_tokens=1,
        cached_tokens=0,
        cost_usd=Decimal("0"),
        stop_reason=None,
        duration_ms=1,
        tool_calls_requested=0,
    )
    context.ledger_recorded = 1
    assert len(usage_ledger.unrecorded(context)) == 1
    stored = usage_ledger.payload(context)
    restored = _context()
    usage_ledger.restore(restored, stored)
    assert restored.ledger == context.ledger and restored.ledger_recorded == 1
    over = _context()
    usage_ledger.restore(over, {"entries": [{"kind": "tool"}, "junk"], "usage_recorded": 9})
    assert len(over.ledger) == 1 and over.ledger_recorded == 1
    untouched = _context()
    usage_ledger.restore(untouched, None)
    usage_ledger.restore(untouched, {"usage_recorded": 3})
    assert untouched.ledger == [] and untouched.ledger_recorded == 0


@pytest.mark.parametrize(
    ("code", "message", "details", "expected"),
    [
        ("other", "Step budget exceeded", {}, None),
        ("budget_exceeded", "x", {"budget": "tokens"}, "tokens"),
        ("budget_exceeded", "Step budget exceeded", {"elapsed_ms": 3}, "steps"),
        ("budget_exceeded", "Cost budget exceeded", {}, "cost"),
        ("budget_exceeded", "something else", {}, "unknown"),
    ],
)
def test_failure_budget_kind(
    code: str, message: str, details: dict[str, Any], expected: Any
) -> None:
    assert failure_budget_kind(code, message, details) == expected


def test_observe_run_end_counts_and_traces_without_langfuse(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "metrics_enabled", True)
    monkeypatch.setattr(langfuse_tracer, "platform_client", lambda: None)
    context = _context()
    context.budget_reached = "cost"
    before = metrics_agent_runs.AGENT_BUDGET_EXHAUSTED_TOTAL.labels(kind="cost")._value.get()
    observe_run_end(
        organization_id=uuid4(),
        user_id=None,
        run_id=uuid4(),
        request_id=None,
        status="completed",
        context=context,
        runtime_ms=1,
    )
    after = metrics_agent_runs.AGENT_BUDGET_EXHAUSTED_TOTAL.labels(kind="cost")._value.get()
    assert after == before + 1


def test_metric_helpers_are_off_without_metrics_and_never_raise(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "metrics_enabled", False)
    metrics_agent_runs.record_agent_step("model")
    metrics_agent_runs.record_agent_run_tokens("completed", 1)
    metrics_agent_runs.record_agent_budget_exhausted("steps")
    monkeypatch.setattr(settings, "metrics_enabled", True)

    class _Broken:
        def labels(self, **_: Any) -> Any:
            raise RuntimeError("no")

    for name in ("AGENT_STEPS_TOTAL", "AGENT_RUN_TOKENS", "AGENT_BUDGET_EXHAUSTED_TOTAL"):
        monkeypatch.setattr(metrics_agent_runs, name, _Broken())
    metrics_agent_runs.record_agent_step("model")
    metrics_agent_runs.record_agent_run_tokens("completed", 1)
    metrics_agent_runs.record_agent_budget_exhausted("steps")


class _Client:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def trace(self, **kwargs: Any) -> _Client:
        self.calls.append(("trace", kwargs))
        return self

    def span(self, **kwargs: Any) -> _Client:
        self.calls.append(("span", kwargs))
        return self

    def generation(self, **kwargs: Any) -> _Client:
        self.calls.append(("generation", kwargs))
        return self

    def end(self) -> None:
        return None


def test_run_trace_goes_to_the_organization_project_and_marks_failed_tools(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    org_client = _Client()
    target = SimpleNamespace(client=org_client, sample_rate=1.0)
    monkeypatch.setattr(langfuse_tracer, "platform_client", lambda: None)
    monkeypatch.setattr(langfuse_org_pool.org_langfuse_pool, "get", lambda _org: target)
    context = _context()
    context.budget_reached = "tokens"
    usage_ledger.record_tool_step(
        context, sequence=1, tool_name="t", outcome="timeout", duration_ms=1
    )
    run_tracing.trace_agent_run(
        organization_id=uuid4(),
        user_id=None,
        run_id=uuid4(),
        request_id="r",
        status="failed",
        context=context,
        runtime_ms=3,
        error_code="budget_exceeded",
    )
    kinds = [kind for kind, _ in org_client.calls]
    assert kinds == ["trace", "span"]
    trace = org_client.calls[0][1]
    assert trace["user_id"] is None and "budget:tokens" in trace["tags"]
    assert org_client.calls[1][1]["level"] == "WARNING"


def test_run_trace_errors_and_unsampled_targets_stay_silent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _Boom:
        def trace(self, **_: Any) -> Any:
            raise RuntimeError("down")

    monkeypatch.setattr(langfuse_tracer, "platform_client", lambda: _Boom())
    monkeypatch.setattr(settings, "langfuse_trace_model_calls", True)
    monkeypatch.setattr(settings, "langfuse_sample_rate", 1.0)
    monkeypatch.setattr(langfuse_org_pool.org_langfuse_pool, "get", lambda _org: None)
    args: dict[str, Any] = {
        "organization_id": uuid4(),
        "user_id": uuid4(),
        "run_id": uuid4(),
        "request_id": None,
        "status": "completed",
        "context": _context(),
        "runtime_ms": None,
        "error_code": None,
    }
    run_tracing.trace_agent_run(**args)
    monkeypatch.setattr(settings, "langfuse_sample_rate", 0.0)
    run_tracing.trace_agent_run(**args)


def test_model_call_events_come_from_the_ledger_in_the_runs_time_kind() -> None:
    run_id = uuid4()
    moment = datetime(2026, 12, 3, 10, 0, tzinfo=UTC)
    entries = [
        {"kind": "model", "sequence": 1, "model": "m", "at": moment.isoformat(), "extra": 1},
        {"kind": "tool", "name": "t", "at": moment.isoformat()},
        {"kind": "final", "at": "garbage"},
        {"at": 5},
        "junk",
    ]
    run = SimpleNamespace(id=run_id, usage_ledger_json={"entries": entries})
    naive = datetime(2026, 12, 3, 9, 0)
    events = model_call_events(run, naive)
    assert [event["data"]["kind"] for _, event in events] == ["model", "final", "model"]
    first_time, first = events[0]
    assert first_time.tzinfo is None and first["event_type"] == "model_call"
    assert first["data"]["model"] == "m" and "extra" not in first["data"]
    assert events[1][0] == naive
    aware = model_call_events(run, moment)
    assert aware[0][0].tzinfo is not None
    assert model_call_events(SimpleNamespace(id=run_id, usage_ledger_json=None), naive) == []
    assert model_call_events(SimpleNamespace(id=run_id), naive) == []


@pytest.mark.asyncio
async def test_chat_tool_calls_are_audited_and_counted(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "metrics_enabled", True)
    rows: list[dict[str, Any]] = []

    class _Audit:
        async def record(self, session: Any, **kwargs: Any) -> bool:
            rows.append(kwargs)
            return True

    def record(
        name: str, *, authorized: bool = True, executed: bool = True, ok: bool = True
    ) -> ChatToolCallRecord:
        return ChatToolCallRecord(
            tool_name=name,
            tool_purpose="p",
            authorized=authorized,
            executed=executed,
            succeeded=ok,
            fallback_used=False,
            latency_ms=3,
            denial_reason=None if authorized else "role",
        )

    result = ToolOrchestrationResult(
        enabled=True,
        tool_calls=[
            record("document_search"),
            record("graph_search", ok=False),
            record("collection_search", authorized=False, executed=False, ok=False),
            record("citation_preview", executed=False, ok=False),
        ],
    )
    org, user, session_id = uuid4(), uuid4(), uuid4()
    before = AGENT_TOOL_CALLS_TOTAL.labels(
        tool_name="document_search", surface="chat", effect="read_only", status="succeeded"
    )._value.get()

    count = await _tool_audit.audit_chat_tool_calls(
        _Audit(),
        object(),
        orchestration=result,
        organization_id=org,
        user_id=user,
        chat_session_id=session_id,
        request_id="req",
    )

    assert count == 3
    assert [row["action"] for row in rows] == [
        "agent.tool_call.succeeded",
        "agent.tool_call.failed",
        "agent.tool_call.denied",
    ]
    assert all(row["organization_id"] == org and row["resource_id"] == session_id for row in rows)
    assert rows[2]["metadata"]["denial_reason"] == "role"
    assert rows[0]["metadata"]["approval_id"] is None
    assert rows[0]["metadata"]["effect_policy"] == "read_only"
    after = AGENT_TOOL_CALLS_TOTAL.labels(
        tool_name="document_search", surface="chat", effect="read_only", status="succeeded"
    )._value.get()
    assert after == before + 1
    for orchestration in (None, ToolOrchestrationResult(enabled=False, tool_calls=[])):
        assert (
            await _tool_audit.audit_chat_tool_calls(
                _Audit(),
                object(),
                orchestration=orchestration,
                organization_id=org,
                user_id=user,
                chat_session_id=session_id,
                request_id=None,
            )
            == 0
        )


def test_replay_lists_model_calls_in_order_without_content() -> None:
    from app.domains.agents.services.trace_service import (
        RetentionPolicySnapshot,
        build_trace_timeline,
    )

    start = datetime(2026, 12, 3, 10, 0)
    context = _context()
    usage_ledger.record_model_call(
        context,
        sequence=1,
        model="m",
        input_tokens=10,
        output_tokens=2,
        cached_tokens=6,
        cost_usd=Decimal("0.01"),
        stop_reason="tool_use",
        duration_ms=7,
        tool_calls_requested=1,
    )
    run = SimpleNamespace(
        id=uuid4(),
        started_at=start,
        created_at=start,
        objective="o",
        surface="api",
        status="running",
        budget_json={},
        steps=[],
        tool_calls=[],
        approvals=[],
        completed_at=None,
        cancelled_at=None,
        usage_ledger_json=usage_ledger.payload(context),
    )
    timeline = build_trace_timeline(run, RetentionPolicySnapshot.full_redact_policy())
    assert [event["event_type"] for event in timeline] == ["run_started", "model_call"]
    data = timeline[1]["data"]
    assert data["stop_reason"] == "tool_use" and data["cached_tokens"] == 6
    assert set(data) <= {
        "kind",
        "sequence",
        "model",
        "input_tokens",
        "output_tokens",
        "cached_tokens",
        "cost_usd",
        "stop_reason",
        "duration_ms",
        "tool_calls_requested",
        "outcome",
    }


@pytest.mark.asyncio
async def test_plan_step_saves_ledger_so_a_crash_resume_counts_it() -> None:
    from app.domains.agents.services.runtime_steps import _save_ledger

    saved: dict[str, Any] = {}

    class _Repo:
        async def update_agent_run(self, session: Any, **kwargs: Any) -> None:
            saved.update(kwargs)

    context = _RuntimeContext(mode=AgentRuntimeMode.answer, question="q", selected_document_ids=[])
    usage_ledger.record_tool_step(
        context, sequence=1, tool_name="t", outcome="success", duration_ms=1, total_tokens=7
    )
    run_id, org = uuid4(), uuid4()
    loop = SimpleNamespace(session=None, run_id=run_id, organization_id=org, context=context)
    await _save_ledger(SimpleNamespace(_repository=_Repo()), loop)  # type: ignore[arg-type]
    assert saved["agent_run_id"] == run_id and saved["organization_id"] == org
    assert saved["usage_ledger"]["entries"][0]["total_tokens"] == 7
