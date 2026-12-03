"""Compact results, truncation, and history compaction (R13-03)."""

from __future__ import annotations

import json
from typing import Any

import pytest

from app.domains.agents.schemas import (
    ToolBudget,
    ToolCall,
    ToolEffectPolicy,
    ToolRedactionPolicy,
    ToolSpec,
    build_tool_success_result,
)
from app.domains.agents.schemas.tool_truncation import size_bytes, truncate_tool_output
from app.domains.agents.services.tool_loop_compaction import (
    compact_history,
    summarize_tool_result,
)
from app.domains.ai.providers.request_parts import ChatMessage


def _spec(
    max_output_bytes: int, output_keys: list[str] | None = None, truncatable: bool = True
) -> ToolSpec:
    return ToolSpec(
        name="documents.get",
        description="Read a document metadata payload for the caller.",
        capability="documents.read",
        effect_policy=ToolEffectPolicy.read_only,
        required_roles=["viewer"],
        budget=ToolBudget(max_output_bytes=max_output_bytes),
        redaction=ToolRedactionPolicy(output_keys=output_keys or []),
        truncatable_output=truncatable,
    )


def _call() -> ToolCall:
    return ToolCall(
        run_id="run-1",
        tool_name="documents.get",
        organization_id="org-1",
        user_id="user-1",
        arguments={},
    )


def _page(count: int, *, offset: int = 0) -> dict[str, Any]:
    return {
        "offset": offset,
        "total": 500,
        "items": [{"chunk_id": f"c{i}", "preview": "p" * 80} for i in range(count)],
    }


def test_output_within_budget_is_untouched() -> None:
    output = _page(2)
    result = build_tool_success_result(_spec(65_536), _call(), output=output)
    assert result.output == output


def test_overflow_drops_tail_items_with_ids_and_continuation() -> None:
    result = build_tool_success_result(_spec(1024), _call(), output=_page(40, offset=10))
    out = result.output
    assert out is not None
    assert size_bytes(out) <= 1024
    block = out["truncation"]
    kept = len(out["items"])
    assert 0 < kept < 40
    assert block["truncated"] is True
    assert block["omitted_items"] == 40 - kept
    assert block["omitted_ids"][0] == f"c{kept}"
    assert len(block["omitted_ids"]) <= 20
    assert block["continuation"] == {"argument": "offset", "value": 10 + kept}


def test_redaction_survives_truncation() -> None:
    output = {"api_key": "sk-secret", "token": "tok-secret", **_page(40)}
    spec = _spec(1024, output_keys=["preview_secret"])
    result = build_tool_success_result(spec, _call(), output=output)
    dumped = json.dumps(result.output)
    assert "sk-secret" not in dumped
    assert "tok-secret" not in dumped
    assert result.output is not None
    assert result.output["truncation"]["truncated"] is True


def test_explicitly_redacted_key_stays_redacted_after_truncation() -> None:
    output = {"internal": "hidden-value", **_page(40)}
    result = build_tool_success_result(_spec(1024, ["internal"]), _call(), output=output)
    assert result.output is not None
    assert result.output["internal"] == "***"
    assert "hidden-value" not in json.dumps(result.output)


def test_long_string_is_shortened() -> None:
    out = truncate_tool_output({"text": "y" * 3000}, 600)
    assert out is not None
    assert size_bytes(out) <= 600
    assert out["text"].endswith("…")
    assert out["truncation"]["omitted_items"] == 0
    assert "continuation" not in out["truncation"]


def test_everything_dropped_when_budget_is_tiny_and_ids_dropped_if_needed() -> None:
    output = {"items": [{"chunk_id": "x" * 30} for _ in range(40)]}
    out = truncate_tool_output(output, 150)
    assert out is not None
    assert size_bytes(out) <= 150
    assert out["items"] == []
    assert "omitted_ids" not in out["truncation"]


def test_unshrinkable_output_returns_none() -> None:
    assert truncate_tool_output({f"k{i}": i for i in range(300)}, 512) is None


def test_non_item_ids_and_non_page_lists() -> None:
    output = {"rows": [{"name": "n" * 100} for _ in range(30)], "items": [], "offset": True}
    out = truncate_tool_output(output, 800)
    assert out is not None
    assert "continuation" not in out["truncation"]
    assert "omitted_ids" not in out["truncation"]
    # Items that are not objects cannot yield IDs.
    out = truncate_tool_output({"items": ["a" * 100] * 30, "offset": 0}, 500)
    assert out is not None
    assert "omitted_ids" not in out["truncation"]


def test_truncation_does_not_mutate_input() -> None:
    output = _page(40)
    before = json.dumps(output)
    truncate_tool_output(output, 1024)
    assert json.dumps(output) == before


def test_second_list_is_cut_when_first_is_gone() -> None:
    output = {
        "a": [{"id": f"a{i}", "t": "q" * 100} for i in range(10)],
        "b": [{"id": f"b{i}", "t": "q" * 100} for i in range(10)],
    }
    out = truncate_tool_output(output, 700)
    assert out is not None
    assert size_bytes(out) <= 700
    assert out["truncation"]["omitted_items"] > 10


def _tool(call_id: str, payload: dict[str, Any] | str) -> ChatMessage:
    content = payload if isinstance(payload, str) else json.dumps(payload)
    return ChatMessage(role="tool", tool_call_id=call_id, content=content)


def test_summary_keeps_ids_counts_and_scalars_and_drops_text() -> None:
    payload = {
        "total": 9,
        "has_more": True,
        "document_id": "doc-1",
        "response": "x" * 400,
        "status": "indexed",
        "items": [{"chunk_id": "c1", "passage": "secret passage"}, {"chunk_id": "c2"}],
        "citations": [{"chunk_id": "c9", "document_id": "doc-1"}],
        "deferred_chunk_ids": ["c3", 7, ""],
        "confidence": {"score": 0.9},
    }
    summary = json.loads(summarize_tool_result(json.dumps(payload)))
    assert summary["compacted"] is True
    assert summary["total"] == 9
    assert summary["status"] == "indexed"
    assert summary["items_count"] == 2
    assert "response" not in summary
    assert "secret passage" not in json.dumps(summary)
    assert summary["ids"] == ["doc-1", "c1", "c2", "c9", "c3"]


def test_summary_caps_ids_and_skips_non_summarizable_content() -> None:
    many = {"items": [{"chunk_id": f"c{i}"} for i in range(80)]}
    summary = json.loads(summarize_tool_result(json.dumps(many)))
    assert len(summary["ids"]) == 50
    assert summary["ids_omitted"] == 30
    for content in ("not json", "[1, 2]", json.dumps({"error": {"code": "x"}})):
        assert summarize_tool_result(content) == content
    done = summarize_tool_result(json.dumps(many))
    assert summarize_tool_result(done) == done


def test_compact_history_keeps_recent_results_and_other_roles() -> None:
    messages = [
        ChatMessage(role="user", content="question"),
        ChatMessage(role="assistant", content="calling"),
        _tool("1", _page(3)),
        _tool("2", _page(3)),
        _tool("3", "plain text"),
        _tool("4", _page(3)),
    ]
    original_recent = messages[5].content
    assert compact_history(messages, keep_recent=2) == 2
    assert json.loads(messages[2].content)["compacted"] is True  # type: ignore[arg-type]
    assert messages[2].tool_call_id == "1"
    assert messages[5].content == original_recent
    assert messages[0].content == "question"
    # Idempotent: nothing left to compact.
    assert compact_history(messages, keep_recent=2) == 0


def test_compact_history_with_non_text_content_and_zero_keep() -> None:
    messages = [_tool("1", _page(2))]
    assert compact_history(messages, keep_recent=0) == 1
    assert compact_history([], keep_recent=4) == 0


def test_compaction_keeps_citation_ids() -> None:
    payload = {"response": "r" * 500, "citations": [{"chunk_id": "cite-1", "document_id": "d1"}]}
    summary = json.loads(summarize_tool_result(json.dumps(payload)))
    assert {"cite-1", "d1"} <= set(summary["ids"])


@pytest.mark.parametrize("keep", [1, 4])
def test_keep_recent_bounds(keep: int) -> None:
    messages = [_tool(str(i), _page(2)) for i in range(6)]
    compact_history(messages, keep_recent=keep)
    compacted = [m for m in messages if json.loads(str(m.content)).get("compacted")]
    assert len(compacted) == 6 - keep


def test_only_the_largest_list_is_cut_when_that_is_enough() -> None:
    output = {
        "big": [{"id": f"b{i}", "t": "q" * 100} for i in range(20)],
        "small": [{"id": "s0"}],
    }
    out = truncate_tool_output(output, 1200)
    assert out is not None
    assert out["small"] == [{"id": "s0"}]
    assert len(out["big"]) < 20


def test_truncated_page_rewrites_next_offset_and_has_more() -> None:
    output = {**_page(40, offset=10), "next_offset": 50, "has_more": False}
    out = build_tool_success_result(_spec(1024), _call(), output=output).output
    assert out is not None
    kept = len(out["items"])
    assert out["next_offset"] == 10 + kept == out["truncation"]["continuation"]["value"]
    assert out["has_more"] is True


def test_grounded_answer_output_over_budget_is_rejected_not_cut() -> None:
    output = {
        "response": "r" * 400,
        "citations": [{"chunk_id": f"c{i}", "snippet": "s" * 80} for i in range(40)],
    }
    spec = _spec(1024, truncatable=False)
    with pytest.raises(ValueError, match="max_output_bytes"):
        build_tool_success_result(spec, _call(), output=output)


def test_default_registry_marks_only_navigation_tools_truncatable() -> None:
    from app.domains.agents.services.tool_registry import build_default_tool_specs

    flags = {s.name: s.truncatable_output for s in build_default_tool_specs()}
    for name in ("search_documents", "list_document_chunks", "list_documents", "read_chunks"):
        assert flags[name] is True
    for name in ("answer_from_context", "summarize_document", "compare_documents"):
        assert flags[name] is False


def test_bare_string_id_lists_are_reported_as_omitted_ids() -> None:
    output = {"deferred_chunk_ids": [f"chunk-{i:03d}-" + "x" * 20 for i in range(40)]}
    out = truncate_tool_output(output, 1500)
    assert out is not None
    block = out["truncation"]
    assert block["omitted_ids"][0].startswith("chunk-")
    assert block["omitted_items"] == 40 - len(out["deferred_chunk_ids"])


def test_member_filtered_page_continuation_never_skips_rows() -> None:
    # A member's page is filtered after fetching: 40 rows were fetched at offset 10, 30 are
    # visible. The continuation may repeat rows but must never point past the cut.
    visible = _page(30, offset=10)
    output = {**visible, "next_offset": 50, "has_more": True}
    out = build_tool_success_result(_spec(1024), _call(), output=output).output
    assert out is not None
    assert out["next_offset"] == 10 + len(out["items"]) <= 50
