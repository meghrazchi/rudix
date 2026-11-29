"""Remaining branches of the evaluation metrics service."""

from __future__ import annotations

from uuid import uuid4

import pytest

from app.domains.evaluations.services.evaluation_metrics_service import (
    EvaluationMetricOptions,
    EvaluationMetricsService,
    RetrievedMetricChunk,
    TrustMetadataEvalCase,
    detect_language_heuristic,
    score_language_adherence,
    score_trust_metadata_case,
)


def _trust(case: TrustMetadataEvalCase, **actual: object) -> dict[str, object]:
    defaults: dict[str, object] = {
        "actual_trust_level": None,
        "actual_not_found": False,
        "actual_citation_support_score": None,
        "actual_confidence_score": None,
        "actual_conflict_detected": False,
        "actual_stale_warning": False,
    }
    defaults.update(actual)
    return score_trust_metadata_case(case, **defaults).as_dict()  # type: ignore[arg-type]


def test_trust_case_without_expectations_passes_and_serialises() -> None:
    result = _trust(TrustMetadataEvalCase())
    assert result["overall_pass"] is True
    assert {k: v for k, v in result.items() if k != "overall_pass"} == {
        "trust_level_match": None,
        "not_found_match": None,
        "citation_support_ok": None,
        "confidence_range_ok": None,
        "conflict_match": None,
        "stale_warning_match": None,
    }


def test_trust_case_scores_each_expectation() -> None:
    case = TrustMetadataEvalCase(
        expected_trust_level="high",
        expected_not_found=False,
        min_citation_support_score=0.5,
        min_confidence_score=0.4,
        max_confidence_score=0.9,
        expected_conflict_detected=True,
        expected_stale_warning=False,
    )
    good = _trust(
        case,
        actual_trust_level="high",
        actual_citation_support_score=0.7,
        actual_confidence_score=0.6,
        actual_conflict_detected=True,
    )
    assert good["overall_pass"] is True and good["confidence_range_ok"] is True

    bad = _trust(
        case,
        actual_trust_level="low",
        actual_not_found=True,
        actual_citation_support_score=0.1,
        actual_confidence_score=0.95,
        actual_stale_warning=True,
    )
    assert bad == {
        "trust_level_match": False,
        "not_found_match": False,
        "citation_support_ok": False,
        "confidence_range_ok": False,
        "conflict_match": False,
        "stale_warning_match": False,
        "overall_pass": False,
    }


def test_trust_case_missing_actuals_fail_and_one_sided_ranges() -> None:
    missing = _trust(
        TrustMetadataEvalCase(min_citation_support_score=0.2, min_confidence_score=0.1)
    )
    assert missing["citation_support_ok"] is False
    assert missing["confidence_range_ok"] is False
    assert missing["overall_pass"] is False

    only_max = TrustMetadataEvalCase(max_confidence_score=0.5)
    assert _trust(only_max, actual_confidence_score=0.4)["confidence_range_ok"] is True
    assert _trust(only_max, actual_confidence_score=0.6)["confidence_range_ok"] is False
    only_min = TrustMetadataEvalCase(min_confidence_score=0.5)
    assert _trust(only_min, actual_confidence_score=0.9)["confidence_range_ok"] is True


def test_detect_language_heuristic() -> None:
    assert detect_language_heuristic("too short") is None
    assert detect_language_heuristic("¿Cuántos días de vacaciones tengo al año?") == "es"
    assert detect_language_heuristic("Wie viele Urlaubstage habe ich für größere Reisen?") == "de"
    assert detect_language_heuristic("Combien de jours de congé ai-je à disposition été?") == "fr"
    assert detect_language_heuristic("How many vacation days do I have each year?") == "en"
    assert detect_language_heuristic("Сколько дней отпуска у меня есть каждый год?") is None


def test_score_language_adherence() -> None:
    english = "How many vacation days do I have each year?"
    assert score_language_adherence(english, "en") == ("en", 1.0)
    assert score_language_adherence(english, "de") == ("en", 0.0)
    assert score_language_adherence(english, None) == (None, None)
    assert score_language_adherence(None, "en") == (None, None)
    assert score_language_adherence("short", "en") == (None, None)


@pytest.mark.parametrize(
    ("value", "default", "expected"),
    [
        (None, True, True),
        (True, False, True),
        (0, True, False),
        (2, False, True),
        (0.0, True, False),
        (0.5, False, True),
        (" YES ", False, True),
        ("off", True, False),
        ("maybe", True, True),
        ("maybe", False, False),
        (["x"], True, True),
    ],
)
def test_normalize_bool(value: object, default: bool, expected: bool) -> None:
    assert EvaluationMetricsService._normalize_bool(value, default=default) is expected


def test_parse_metric_options_normalises_strings() -> None:
    assert EvaluationMetricsService._normalize_metric_option_string(5) is None
    assert EvaluationMetricsService._normalize_metric_option_string("  ") is None
    options = EvaluationMetricsService.parse_metric_options(
        {"faithfulness": "true", "judge_provider": "  ", "model_name": " gpt-x "}
    )
    assert options == EvaluationMetricOptions(
        faithfulness_enabled=True,
        answer_relevance_enabled=False,
        judge_provider="llm_judge",
        judge_model_name="gpt-x",
    )


def _score(**overrides: object):  # type: ignore[no-untyped-def]
    kwargs: dict[str, object] = {
        "expected_document_id": None,
        "expected_page_number": None,
        "expected_answer": "Twenty days.",
        "generated_answer": "Twenty days.",
        "not_found": False,
        "retrieved_chunks": [],
        "selected_chunk_count": 0,
        "citation_count": 0,
        "citation_accuracy_score": None,
        "latency_ms": 1,
        "cost_usd": 0.0,
        "token_input_count": 0,
        "token_output_count": 0,
        "options": EvaluationMetricOptions(),
    }
    kwargs.update(overrides)
    return EvaluationMetricsService().score_question(**kwargs)  # type: ignore[arg-type]


def test_score_question_without_expected_reference_has_no_retrieval_metrics() -> None:
    metrics = _score(retrieved_chunks=[RetrievedMetricChunk(document_id=uuid4(), page_number=1)])
    assert metrics.retrieval_hit_rate is None
    assert metrics.retrieval_mrr is None
    assert metrics.context_precision is None
    assert metrics.context_recall is None


def test_mrr_skips_chunks_from_other_documents_and_pages() -> None:
    wanted, other = uuid4(), uuid4()
    chunks = [
        RetrievedMetricChunk(document_id=other, page_number=3),
        RetrievedMetricChunk(document_id=wanted, page_number=9),
        RetrievedMetricChunk(document_id=wanted, page_number=3),
    ]
    metrics = _score(
        expected_document_id=wanted,
        expected_page_number=3,
        retrieved_chunks=chunks,
        selected_chunk_count=3,
    )
    assert metrics.retrieval_mrr == pytest.approx(1 / 3, abs=1e-3)
    assert metrics.context_precision == pytest.approx(1 / 3, abs=1e-3)
    assert metrics.retrieval_hit_rate == 1.0

    miss = _score(expected_document_id=uuid4(), retrieved_chunks=chunks)
    assert miss.retrieval_mrr is None
    assert miss.retrieval_hit_rate == 0.0
    assert miss.context_recall == 0.0
    empty = _score(expected_page_number=1, retrieved_chunks=[])
    assert empty.context_precision == 0.0
    assert EvaluationMetricOptions(faithfulness_enabled=True).as_dict() == {
        "faithfulness_enabled": True,
        "answer_relevance_enabled": False,
        "judge_provider": "llm_judge",
        "judge_model_name": None,
    }
    as_dict = miss.as_dict()
    assert as_dict["retrieval_hit_rate"] == 0.0 and as_dict["not_found"] is False
