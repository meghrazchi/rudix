"""Agent-task dataset spec and scoring (1.3.0, R13-08): spec validation, tool-choice
precision and recall, success rules, groundedness, citation and refusal accuracy."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.domains.evaluations.schemas.agent_task import (
    AgentTaskSpec,
    agent_task_spec,
    dataset_type_of,
    normalize_agent_task_metadata,
    validate_dataset_scope,
)
from app.domains.evaluations.schemas.evaluations import (
    CreateEvaluationQuestionRequest,
    UpdateEvaluationQuestionRequest,
    UpdateEvaluationSetRequest,
)
from app.domains.evaluations.services.agent_task_metrics import (
    AgentTaskObservation,
    score_agent_task,
    summarize_agent_tasks,
)

DOC = "11111111-1111-1111-1111-111111111111"
CHUNK = "22222222-2222-2222-2222-222222222222"
OTHER = "33333333-3333-3333-3333-333333333333"


def _done(**kwargs: object) -> AgentTaskObservation:
    base: dict[str, object] = {
        "status": "completed",
        "tools_called": ("search_documents", "answer_from_context"),
        "steps": 3,
        "total_tokens": 300,
        "cost_usd": 0.02,
        "answer": "Remote work is allowed TWO DAYS a week.",
        "citations": ((DOC, CHUNK),),
        "runtime_engine": "tool_loop",
    }
    base.update(kwargs)
    return AgentTaskObservation(**base)  # type: ignore[arg-type]


# -- spec ---------------------------------------------------------------------------------


def test_spec_normalizes_tool_names_and_facts() -> None:
    spec = AgentTaskSpec.model_validate(
        {
            "expected_tools": [" search_documents ", "search_documents", "read_chunks"],
            "required_facts": [" two days "],
            "required_citations": [{"document_id": DOC}],
        }
    )
    assert spec.expected_tools == ["search_documents", "read_chunks"]
    assert spec.required_facts == ["two days"]
    assert spec.expected_tool_order == "set"


@pytest.mark.parametrize(
    "raw",
    [
        {"expected_tools": [" "]},
        {"forbidden_tools": ["x" * 121]},
        {"required_facts": [""]},
        {"expected_tools": ["a_tool"], "forbidden_tools": ["a_tool"]},
        {"expect_not_found": True, "required_facts": ["x"]},
        {"max_steps": 0},
        {"unknown_key": 1},
        {"required_citations": [{"document_id": "not-a-uuid"}]},
    ],
)
def test_spec_rejects_invalid_values(raw: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        AgentTaskSpec.model_validate(raw)


def test_dataset_type_and_scope_validation() -> None:
    assert dataset_type_of(None) == "rag"
    assert dataset_type_of({"dataset_type": "agent_task"}) == "agent_task"
    assert dataset_type_of({"dataset_type": "other"}) == "rag"
    assert validate_dataset_scope(None) is None
    assert validate_dataset_scope({"tags": []}) == {"tags": []}
    with pytest.raises(ValueError, match="dataset_type"):
        validate_dataset_scope({"dataset_type": "agents"})


def test_metadata_normalization_and_safe_error() -> None:
    assert normalize_agent_task_metadata(None) is None
    assert normalize_agent_task_metadata({"tags": ["a"]}) == {"tags": ["a"]}
    normalized = normalize_agent_task_metadata({"agent_task": {"document_ids": [DOC]}})
    assert normalized is not None
    assert normalized["agent_task"]["document_ids"] == [DOC]  # type: ignore[index]
    with pytest.raises(ValueError, match="at max_tokens") as raised:
        normalize_agent_task_metadata({"agent_task": {"max_tokens": "secret-value"}})
    assert "secret-value" not in str(raised.value)
    with pytest.raises(ValueError, match="at agent_task"):
        normalize_agent_task_metadata(
            {"agent_task": {"expect_not_found": True, "required_facts": ["x"]}}
        )
    assert agent_task_spec(None) == AgentTaskSpec()
    assert agent_task_spec({"agent_task": {"max_steps": 2}}).max_steps == 2


def test_request_schemas_validate_agent_tasks_and_dataset_type() -> None:
    created = CreateEvaluationQuestionRequest(
        question="Q?", metadata={"agent_task": {"expected_tools": ["read_chunks"]}}
    )
    assert created.metadata["agent_task"]["expected_tool_order"] == "set"  # type: ignore[index]
    with pytest.raises(ValidationError, match=r"metadata\.agent_task is invalid"):
        CreateEvaluationQuestionRequest(question="Q?", metadata={"agent_task": {"max_steps": -1}})
    assert UpdateEvaluationQuestionRequest().metadata is None
    with pytest.raises(ValidationError):
        UpdateEvaluationQuestionRequest(metadata={"agent_task": {"bad": True}})
    assert UpdateEvaluationSetRequest(scope={"dataset_type": "agent_task"}).scope == {
        "dataset_type": "agent_task"
    }
    with pytest.raises(ValidationError):
        UpdateEvaluationSetRequest(scope={"dataset_type": "agents"})


# -- scoring ------------------------------------------------------------------------------


def test_successful_task_with_sequence_and_citations() -> None:
    spec = AgentTaskSpec(
        expected_tools=["search_documents", "answer_from_context"],
        expected_tool_order="sequence",
        required_facts=["two days"],
        required_citations=[{"document_id": DOC, "chunk_id": CHUNK}],  # type: ignore[list-item]
        max_steps=3,
        max_tokens=300,
    )
    score = score_agent_task(spec, _done())
    assert score.success is True
    assert score.failure_reasons == ()
    assert score.tool_precision == 1.0
    assert score.tool_recall == 1.0
    assert score.unnecessary_calls == 0
    assert score.grounded is True
    assert score.citation_accuracy == 1.0
    assert score.refusal_correct is None
    assert score.as_dict()["failure_reasons"] == []


def test_failure_reasons_cover_every_rule() -> None:
    spec = AgentTaskSpec(
        expected_tools=["read_chunks"],
        forbidden_tools=["compare_documents"],
        required_facts=["four days"],
        required_citations=[{"document_id": OTHER}],  # type: ignore[list-item]
        max_steps=1,
        max_tokens=10,
    )
    observation = _done(tools_called=("compare_documents", "search_documents"))
    score = score_agent_task(spec, observation)
    assert score.success is False
    assert set(score.failure_reasons) == {
        "forbidden_tool_called",
        "expected_tools_not_called",
        "missing_facts",
        "missing_citations",
        "max_steps_exceeded",
        "max_tokens_exceeded",
    }
    assert score.forbidden_called == ("compare_documents",)
    assert score.tool_precision == 0.0
    assert score.tool_recall == 0.0
    assert score.unnecessary_calls == 2
    assert score.citation_accuracy == 0.0


def test_sequence_order_and_chunk_match() -> None:
    spec = AgentTaskSpec(
        expected_tools=["answer_from_context", "search_documents"],
        expected_tool_order="sequence",
        required_citations=[{"document_id": DOC, "chunk_id": OTHER}],  # type: ignore[list-item]
    )
    score = score_agent_task(spec, _done(citations=((OTHER, None), (DOC, None), (DOC, CHUNK))))
    assert "expected_tool_order_not_followed" in score.failure_reasons
    assert "missing_citations" in score.failure_reasons


def test_refusal_rules() -> None:
    refuse = AgentTaskSpec(expect_not_found=True)
    refused = _done(answer="Not found", not_found=True, citations=())
    assert score_agent_task(refuse, refused).refusal_correct is True
    assert score_agent_task(refuse, refused).grounded is None
    answered = score_agent_task(refuse, _done())
    assert answered.refusal_correct is False
    assert "answered_when_not_found_expected" in answered.failure_reasons
    expected_answer = score_agent_task(AgentTaskSpec(), refused)
    assert "not_found_when_answer_expected" in expected_answer.failure_reasons
    ungrounded = score_agent_task(AgentTaskSpec(), _done(citations=()))
    assert ungrounded.grounded is False


def test_failed_run_and_no_expected_tools() -> None:
    failed = AgentTaskObservation(status="failed", error_code="budget_exceeded")
    score = score_agent_task(AgentTaskSpec(expect_not_found=True), failed)
    assert score.failure_reasons == ("run_not_completed",)
    assert score.refusal_correct is False
    assert score.tool_precision is None and score.tool_recall is None
    assert score.grounded is None
    nothing_called = score_agent_task(
        AgentTaskSpec(expected_tools=["read_chunks"]), _done(tools_called=())
    )
    assert nothing_called.tool_precision is None
    assert nothing_called.tool_recall == 0.0


def test_summary_counts_failed_tasks_and_groups() -> None:
    spec = AgentTaskSpec(expected_tools=["search_documents"])
    ok = _done(budget_reached="tokens")
    other = _done(runtime_engine=None, answer="nothing", tools_called=("read_chunks",))
    scores = [score_agent_task(spec, ok), score_agent_task(spec, other)]
    summary = summarize_agent_tasks(scores, [ok, other], failed_count=2)
    assert summary["agent_task_count"] == 4
    assert summary["agent_task_failed_count"] == 2
    assert summary["agent_task_success_count"] == 1
    assert summary["agent_task_success_rate"] == 0.25
    assert summary["agent_tool_precision"] == 0.25
    assert summary["agent_steps_per_task"] == 3.0
    assert summary["agent_tokens_per_task"] == 300.0
    assert summary["agent_runtime_engines"] == {"tool_loop": 1, "unknown": 1}
    assert summary["agent_budget_stops"] == {"tokens": 1}
    assert summary["agent_failure_reasons"] == {"expected_tools_not_called": 1}
    empty = summarize_agent_tasks([], [])
    assert empty["agent_task_success_rate"] is None
    assert empty["agent_tokens_per_task"] is None
    assert empty["agent_groundedness_score"] is None
