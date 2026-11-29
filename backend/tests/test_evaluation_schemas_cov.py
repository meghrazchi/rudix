"""Coverage round 2: validators of the evaluation request schemas."""

from __future__ import annotations

import json
from typing import Any

import pytest
from pydantic import ValidationError

from app.domains.evaluations.schemas.evaluations import (
    ConvertFeedbackToCasesRequest,
    CreateEvaluationQuestionRequest,
    CreateEvaluationSetRequest,
    EvaluationChunkingComparisonTargetInput,
    EvaluationRunConfig,
    ImportCaseRow,
    ImportCasesRequest,
    RunEvaluationRequest,
    TriggerBenchmarkRunRequest,
    UpdateEvaluationQuestionRequest,
    UpdateEvaluationSetRequest,
)

PROFILE = {"strategy": "token_recursive", "chunk_size_tokens": 300, "chunk_overlap_tokens": 30}


def _rejects(model: Any, message: str, **data: Any) -> None:
    with pytest.raises(ValidationError) as info:
        model(**data)
    assert message in str(info.value)


def test_set_requests_trim_and_reject_blank_values() -> None:
    created = CreateEvaluationSetRequest(name="  Set  ", description="  d  ")
    assert (created.name, created.description) == ("Set", "d")
    assert CreateEvaluationSetRequest(name="x", description=None).description is None
    _rejects(CreateEvaluationSetRequest, "name must not be blank", name="   ")
    _rejects(CreateEvaluationSetRequest, "description must not be blank", name="x", description=" ")

    assert UpdateEvaluationSetRequest(name=None).name is None
    assert UpdateEvaluationSetRequest(name=" N ").name == "N"
    _rejects(UpdateEvaluationSetRequest, "name must not be blank", name="  ")


def test_question_requests_normalise_text_and_tags() -> None:
    created = CreateEvaluationQuestionRequest(
        question=" Q? ", expected_answer=" A ", tags=[" a ", "b"]
    )
    assert (created.question, created.expected_answer, created.tags) == ("Q?", "A", ["a", "b"])
    assert (
        CreateEvaluationQuestionRequest(question="q", expected_answer=None).expected_answer is None
    )
    _rejects(CreateEvaluationQuestionRequest, "question must not be blank", question="  ")
    _rejects(
        CreateEvaluationQuestionRequest,
        "expected_answer must not be blank",
        question="q",
        expected_answer="  ",
    )
    _rejects(
        CreateEvaluationQuestionRequest,
        "tags must not contain blank values",
        question="q",
        tags=["ok", " "],
    )

    update = UpdateEvaluationQuestionRequest(question=" Q ", tags=[" t "])
    assert (update.question, update.tags) == ("Q", ["t"])
    empty = UpdateEvaluationQuestionRequest(question=None, tags=None)
    assert empty.question is None and empty.tags is None
    _rejects(UpdateEvaluationQuestionRequest, "question must not be blank", question="  ")
    _rejects(UpdateEvaluationQuestionRequest, "tags must not contain blank values", tags=[""])


def test_import_case_and_import_request_parsing() -> None:
    assert ImportCaseRow(question=" q ").question == "q"
    _rejects(ImportCaseRow, "question must not be blank", question="  ")
    rows = json.dumps([{"question": "q"}])
    assert ImportCasesRequest(format="json", data=rows).skip_duplicates is True
    _rejects(ImportCasesRequest, "not valid JSON", format="json", data="{nope")
    _rejects(ImportCasesRequest, "must be an array", format="json", data="{}")
    assert ImportCasesRequest(format="csv", data="question,expected_answer\nq,a\n").format == "csv"
    _rejects(ImportCasesRequest, "must include a 'question' column", format="csv", data="a,b\n1,2")


def test_feedback_conversion_request_validation() -> None:
    ok = ConvertFeedbackToCasesRequest(evaluation_set_id=" set-1 ", feedback_ids=[" f1 ", "f2"])
    assert ok.evaluation_set_id == "set-1" and ok.feedback_ids == ["f1", "f2"]
    _rejects(
        ConvertFeedbackToCasesRequest,
        "evaluation_set_id must not be blank",
        evaluation_set_id="    ",
        feedback_ids=["f"],
    )
    _rejects(
        ConvertFeedbackToCasesRequest,
        "feedback_ids must not contain blank values",
        evaluation_set_id="set-1",
        feedback_ids=["f", "  "],
    )


def test_chunking_comparison_target_requires_exactly_one_source() -> None:
    assert (
        EvaluationChunkingComparisonTargetInput(label=" L ", chunking_profile_id="p").label == "L"
    )
    assert (
        EvaluationChunkingComparisonTargetInput(label=None, chunking_profile_id="p").label is None
    )
    _rejects(
        EvaluationChunkingComparisonTargetInput,
        "must not be blank",
        label="  ",
        chunking_profile_id="p",
    )
    _rejects(
        EvaluationChunkingComparisonTargetInput,
        "not both",
        chunking_profile_id="p",
        chunking_profile_config=PROFILE,
    )
    _rejects(EvaluationChunkingComparisonTargetInput, "requires chunking_profile_id or", label="x")


def test_run_config_validators() -> None:
    config = EvaluationRunConfig(
        run_name=" Run ", model_name=" gpt-x ", selected_document_ids=[" d1 "]
    )
    assert (config.run_name, config.model_name, config.selected_document_ids) == (
        "Run",
        "gpt-x",
        ["d1"],
    )
    base = EvaluationRunConfig(run_name=None, model_name=None)
    assert base.run_name is None and base.model_name is None
    _rejects(EvaluationRunConfig, "run_name must not be blank", run_name="  ")
    _rejects(EvaluationRunConfig, "model_name must not be blank", model_name="   ")
    _rejects(
        EvaluationRunConfig,
        "selected_document_ids must not contain blank values",
        selected_document_ids=["a", " "],
    )
    _rejects(
        EvaluationRunConfig,
        "Provide either chunking_profile_id or chunking_profile_config, not both",
        chunking_profile_id="p",
        chunking_profile_config=PROFILE,
    )
    targets = [{"chunking_profile_id": "a"}, {"chunking_profile_id": "b"}]
    _rejects(
        EvaluationRunConfig,
        "not both",
        chunking_profile_id="p",
        comparison_targets=targets,
    )
    _rejects(
        EvaluationRunConfig,
        "at least two profiles",
        comparison_targets=[{"chunking_profile_id": "a"}],
    )
    assert len(EvaluationRunConfig(comparison_targets=targets).comparison_targets) == 2


def test_run_request_and_benchmark_trigger_validators() -> None:
    assert RunEvaluationRequest(evaluation_set_id=" set-1 ").evaluation_set_id == "set-1"
    _rejects(RunEvaluationRequest, "evaluation_set_id must not be blank", evaluation_set_id="   ")
    assert TriggerBenchmarkRunRequest(suite_id=" suite ").suite_id == "suite"
    _rejects(TriggerBenchmarkRunRequest, "suite_id must not be blank", suite_id="  ")
