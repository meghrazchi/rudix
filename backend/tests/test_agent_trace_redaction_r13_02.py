"""Trace redaction of nested document text (R13-02): ``read_chunks`` keeps chunk text under
``items[].passage``, which shared (fully redacted) traces and ``redact_raw_content`` retention
policies must remove at any depth, in tool call outputs and in step outputs."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

from app.domains.agents.services.trace_redaction import (
    REDACTED,
    redact_keys_deep,
    redact_step_outputs,
    scrub_sensitive_keys,
)
from app.domains.agents.services.trace_service import (
    RetentionPolicySnapshot,
    build_trace_timeline,
)

PASSAGE = "The retention period for payroll records is seven years."


def _read_chunks_output() -> dict[str, Any]:
    return {
        "token_cap": 2000,
        "items": [
            {
                "chunk_id": str(uuid4()),
                "document_id": str(uuid4()),
                "filename": "Handbook.pdf",
                "page_number": 3,
                "chunk_index": 2,
                "passage": PASSAGE,
                "truncated": False,
            }
        ],
        "unavailable_chunk_ids": [],
    }


def _run_with_read_chunks() -> SimpleNamespace:
    started = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
    step = SimpleNamespace(
        id=uuid4(),
        sequence=1,
        step_name="read_chunks",
        status="completed",
        started_at=started,
        completed_at=started + timedelta(seconds=1),
        duration_ms=1000,
        inputs_json={"chunk_ids": ["x"]},
        outputs_json={"result": _read_chunks_output()},
        metrics_json={},
        observation_json={},
        error_message=None,
        error_details_json=None,
    )
    tool_call = SimpleNamespace(
        id=uuid4(),
        agent_step_id=step.id,
        call_id="call-1",
        tool_name="read_chunks",
        surface="api",
        effect_policy="read_only",
        attempt_number=1,
        status="succeeded",
        started_at=started,
        completed_at=started + timedelta(seconds=1),
        arguments_json={"chunk_ids": ["x"]},
        output_json=_read_chunks_output(),
        error_json=None,
        input_size_bytes=10,
        output_size_bytes=200,
        latency_ms=12,
    )
    return SimpleNamespace(
        id=uuid4(),
        objective="Find the payroll retention period",
        surface="api",
        status="completed",
        budget_json={},
        started_at=started,
        created_at=started,
        completed_at=started + timedelta(seconds=2),
        cancelled_at=None,
        total_cost_usd=None,
        outcome_json={},
        error_message=None,
        error_details_json=None,
        observations_json={},
        steps=[step],
        tool_calls=[tool_call],
        approvals=[],
    )


def test_shared_trace_policy_removes_read_chunks_passages() -> None:
    timeline = build_trace_timeline(
        _run_with_read_chunks(), RetentionPolicySnapshot.full_redact_policy()
    )
    dumped = json.dumps(timeline)
    assert PASSAGE not in dumped
    tool_result = next(e for e in timeline if e["event_type"] == "tool_result")
    item = tool_result["data"]["output"]["items"][0]
    assert item["passage"] == REDACTED
    # Citation-safe metadata stays readable.
    assert item["filename"] == "Handbook.pdf" and item["page_number"] == 3
    step_done = next(e for e in timeline if e["event_type"] == "step_completed")
    assert step_done["data"]["outputs"]["result"]["items"][0]["passage"] == REDACTED


def test_redact_raw_content_policy_removes_passages() -> None:
    policy = RetentionPolicySnapshot(redact_raw_content=True)
    assert PASSAGE not in json.dumps(build_trace_timeline(_run_with_read_chunks(), policy))


def test_default_policy_keeps_passages_for_the_owner() -> None:
    timeline = build_trace_timeline(_run_with_read_chunks(), RetentionPolicySnapshot.default())
    assert PASSAGE in json.dumps(timeline)


def test_redact_keys_deep_walks_dicts_and_lists() -> None:
    keys = frozenset({"passage", "text"})
    value = {"Text": "a", "rows": [{"passage": "b", "n": 1}, ["c", {"text": "d"}]], "n": 2}
    assert redact_keys_deep(value, keys) == {
        "Text": REDACTED,
        "rows": [{"passage": REDACTED, "n": 1}, ["c", {"text": REDACTED}]],
        "n": 2,
    }


def test_redact_keys_deep_redacts_containers_past_the_depth_limit() -> None:
    keys = frozenset({"passage"})
    nested_dict: Any = {"passage": "secret"}
    nested_list: Any = ["secret"]
    for _ in range(8):
        nested_dict = {"next": nested_dict}
        nested_list = [nested_list]
    assert "secret" not in json.dumps(redact_keys_deep(nested_dict, keys))
    assert "secret" not in json.dumps(redact_keys_deep(nested_list, keys))


def test_redact_step_outputs_removes_llm_text_when_prompts_are_redacted() -> None:
    policy = RetentionPolicySnapshot(redact_prompts=True)
    result = redact_step_outputs({"llm_response": "secret answer", "n": 1}, policy)
    assert result == {"llm_response": REDACTED, "n": 1}


def test_scrub_sensitive_keys_stops_at_the_depth_limit() -> None:
    nested: Any = {"token": "deep"}
    for _ in range(8):
        nested = {"next": nested}
    scrubbed = scrub_sensitive_keys({"token": "top", "inner": nested})
    assert scrubbed["token"] == REDACTED
    # Past the depth limit the nested value is returned unchanged, not walked further.
    assert "deep" in json.dumps(scrubbed)
