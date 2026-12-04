"""The chunks a ``tool_loop`` run retrieved (R13-04): IDs and scores only, from grounded
tool citations and ``read_chunks`` items, restored on resume from completed steps."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from app.domains.agents.schemas import AgentRuntimeMode
from app.domains.agents.services.tool_loop_evidence import RunEvidence, answer_key
from app.domains.agents.services.tool_loop_resume import restore_evidence
from app.models.enums import AgentStepStatus

A = "11111111-1111-1111-1111-111111111111"
B = "22222222-2222-2222-2222-222222222222"
C = "33333333-3333-3333-3333-333333333333"


def _answer(*citations: Any, not_found: bool = False) -> dict[str, Any]:
    return {"response": "x", "not_found": not_found, "citations": list(citations)}


def test_grounded_citations_keep_valid_ids_and_best_scores() -> None:
    evidence = RunEvidence()
    evidence.record(
        "answer_from_context",
        _answer(
            {"chunk_id": A, "similarity_score": 0.4, "rerank_score": True},
            {"chunk_id": "not-a-uuid"},
            {"chunk_id": 7},
            "not-a-dict",
        ),
    )
    evidence.record(
        "summarize_document",
        {
            "summary": "y",
            "citations": [{"chunk_id": A, "similarity_score": 0.9, "rerank_score": 2}],
        },
    )
    assert list(evidence.chunks) == [A]
    assert evidence.chunks[A].similarity_score == 0.9
    assert evidence.chunks[A].rerank_score == 2.0
    assert len(evidence.answered) == 2


def test_not_found_and_uncited_answers_are_not_drafts() -> None:
    evidence = RunEvidence()
    evidence.record("answer_from_context", _answer({"chunk_id": A}, not_found=True))
    evidence.record("answer_from_context", {"response": "x", "citations": "bad"})
    assert evidence.answered == []
    assert evidence.draft(budget_reached=True) is None
    assert list(evidence.chunks) == [A]


def test_read_chunks_items_are_evidence_and_force_a_new_generation() -> None:
    evidence = RunEvidence()
    evidence.record("answer_from_context", _answer({"chunk_id": A}))
    draft = evidence.draft(budget_reached=False)
    assert draft is not None and draft.chunk_ids == [A]
    evidence.record("read_chunks", {"items": [{"chunk_id": B}, {"chunk_id": None}, "bad"]})
    evidence.record("read_chunks", {"items": "bad"})
    evidence.record("search_documents", {"items": [{"chunk_id": C}]})
    assert list(evidence.chunks) == [A, B]
    assert evidence.read_passages == 1
    assert evidence.draft(budget_reached=False) is None
    # A budget stop never generates again: the last grounded answer is verified.
    assert evidence.draft(budget_reached=True) is draft


def test_two_grounded_answers_need_a_new_generation() -> None:
    evidence = RunEvidence()
    evidence.record("answer_from_context", _answer({"chunk_id": A}))
    evidence.record("compare_documents", {"comparison": "z", "citations": [{"chunk_id": B}]})
    assert evidence.draft(budget_reached=False) is None
    last = evidence.draft(budget_reached=True)
    assert last is not None and last.tool_name == "compare_documents"


def test_answer_key_by_mode() -> None:
    assert answer_key(AgentRuntimeMode.summarize) == "summary"
    assert answer_key(AgentRuntimeMode.auto) == "response"


def test_restore_evidence_reads_completed_steps_in_order() -> None:
    def _step(sequence: int, status: str, tool: str, outputs: Any) -> Any:
        return SimpleNamespace(
            sequence=sequence,
            status=status,
            inputs_json={"tool_name": tool},
            outputs_json=outputs,
        )

    evidence = restore_evidence(
        [
            _step(3, AgentStepStatus.completed.value, "read_chunks", {"items": [{"chunk_id": C}]}),
            _step(
                1, AgentStepStatus.completed.value, "answer_from_context", _answer({"chunk_id": A})
            ),
            _step(2, AgentStepStatus.failed.value, "read_chunks", {"items": [{"chunk_id": B}]}),
            _step(4, AgentStepStatus.completed.value, "read_chunks", None),
        ]
    )
    assert list(evidence.chunks) == [A, C]


def test_an_answer_with_fallback_citations_is_evidence_but_never_a_draft() -> None:
    evidence = RunEvidence()
    output = _answer({"chunk_id": A}, {"chunk_id": B})
    output["debug"] = {"citation_fallback_used": True}
    evidence.record("answer_from_context", output)
    assert list(evidence.chunks) == [A, B]
    assert evidence.draft(budget_reached=True) is None


def test_chunks_from_a_non_answering_tool_force_a_new_generation() -> None:
    evidence = RunEvidence()
    evidence.record("answer_from_context", _answer({"chunk_id": B}, not_found=True))
    evidence.record("answer_from_context", _answer({"chunk_id": A}))
    assert len(evidence.answered) == 1
    assert evidence.draft(budget_reached=False) is None
    assert evidence.needs_generation(budget_reached=False)
    assert not evidence.needs_generation(budget_reached=True)


def test_re_reading_cited_chunks_keeps_the_single_answer() -> None:
    evidence = RunEvidence()
    assert not evidence.needs_generation(budget_reached=False)
    evidence.record("answer_from_context", _answer({"chunk_id": A}))
    evidence.record("read_chunks", {"items": [{"chunk_id": A}]})
    assert evidence.draft(budget_reached=False) is not None
    assert not evidence.needs_generation(budget_reached=False)
