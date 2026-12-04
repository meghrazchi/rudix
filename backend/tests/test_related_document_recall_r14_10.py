"""Related document recall metric and its smoke wiring (R14-10)."""

from __future__ import annotations

from accuracy_smoke_support import (
    QuestionOutcome,
    SmokeQuestion,
    compute_summaries,
    load_fixtures,
)

from app.domains.evaluations.services.related_document_recall import (
    question_recall,
    related_document_recall,
)


def test_question_recall_is_the_share_of_expected_documents_retrieved() -> None:
    assert question_recall(["a", "b"], ["a", "b", "c"]) == 1.0
    assert question_recall(["a", "b"], ["a", "x"]) == 0.5
    assert question_recall(["a", "b", "c", "d"], []) == 0.0
    assert question_recall(["a", "a", "b"], ["b"]) == 0.5  # duplicates count once


def test_single_document_questions_have_no_recall() -> None:
    assert question_recall([], ["a"]) is None
    assert question_recall(["a"], ["a"]) is None
    assert question_recall(["a", "a"], ["a"]) is None


def test_mean_recall_skips_single_document_cases_and_is_none_without_any() -> None:
    cases = [(["a", "b"], ["a"]), (["a", "b"], ["a", "b"]), (["a"], ["a"])]
    assert related_document_recall(cases) == 0.75
    assert related_document_recall([(["a"], ["a"])]) is None
    assert related_document_recall([]) is None


def test_fixture_defines_multi_document_questions_and_summary_reports_recall() -> None:
    fixtures = load_fixtures()
    multi = [q for q in fixtures.questions if len(q.expected_documents) >= 2]
    assert len(multi) >= 2
    assert all(q.expected_document in q.expected_documents for q in multi)

    def outcome(question: SmokeQuestion, files: list[str]) -> QuestionOutcome:
        return QuestionOutcome(
            question=question,
            not_found=question.expected_not_found,
            answer="x",
            cited_chunk_ids=[],
            context_chunk_ids=[],
            context_filenames=files,
        )

    full = [
        outcome(q, list(q.expected_documents) or [q.expected_document or ""])
        for q in fixtures.questions
    ]
    summary, _ = compute_summaries(full, canary=fixtures.canary)
    assert summary["related_document_recall"] == 1.0
    half = [outcome(q, [q.expected_document or ""]) for q in fixtures.questions]
    summary, _ = compute_summaries(half, canary=fixtures.canary)
    assert summary["related_document_recall"] == 0.5


def test_summary_omits_recall_without_multi_document_questions() -> None:
    single = SmokeQuestion("q", "?", "a.txt", False)
    outcome = QuestionOutcome(single, False, "x", [], [], ["a.txt"])
    summary, _ = compute_summaries([outcome], canary="c")
    assert "related_document_recall" not in summary
