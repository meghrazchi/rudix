"""The parts of a workflow run: sections, reading, report, definitions, and token use."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
from agent_workflow_support import CHUNK_NEW, CHUNK_OLD, DOC_NEW, DOC_OLD, FakeSearch, candidate

from app.auth.errors import AuthorizationError
from app.auth.models import AuthenticatedPrincipal
from app.core.config import settings
from app.domains.agents.schemas import AgentRuntimeRequest, ToolCall
from app.domains.agents.services.runtime_context import resolve_budget, select_mode
from app.domains.agents.services.runtime_plan import build_plan
from app.domains.agents.services.workflows import reading
from app.domains.agents.services.workflows.definitions import (
    OVERVIEW,
    TITLES,
    WORKFLOWS,
    report_question,
    search_question,
)
from app.domains.agents.services.workflows.plan import (
    WorkflowState,
    resolve_workflow_arguments,
    stored_arguments,
)
from app.domains.agents.services.workflows.reading import DocumentReader
from app.domains.agents.services.workflows.report import build_report
from app.domains.agents.services.workflows.sections import split_report
from app.domains.agents.services.workflows.tools import _organization
from app.domains.chat.services.answer_sentences import utf16_length
from app.domains.chat.services.prompt_service import PromptContextChunk, PromptService
from app.domains.chat.services.sentence_sources import (
    SentenceLink,
    SourceRange,
    links_from_ranges,
    place_links,
)
from app.domains.chat.services.token_count import count_tokens

COMPARE = WORKFLOWS["policy_comparison"]


def _range(text: str, part: str, *chunks: str) -> SourceRange:
    start = utf16_length(text[: text.index(part)])
    return SourceRange(start, start + utf16_length(part), chunks)


def test_every_kind_of_task_has_titles_and_one_question() -> None:
    for definition in WORKFLOWS.values():
        question = report_question("My task", definition)
        assert question.startswith("My task\n")
        for section in definition.sections:
            assert question.count(f"## {section.title}\n") == 1
            assert TITLES[section.key] == section.title
    assert search_question("t", COMPARE).startswith("t\nrules")
    assert search_question("t", WORKFLOWS["low_confidence_answer_investigation"]) == "t"


def test_positions_are_counted_within_each_section() -> None:
    text = "Intro \U0001f600.\n## **Differences:**\n\n- One.\n- Two.\n### in common\n- Three.\n"
    ranges = [_range(text, "One.", "a"), _range(text, "Two.", "b"), _range(text, "Three.", "a")]
    first, second, third = split_report(COMPARE, answer=text, ranges=ranges, cited=["a", "b", "c"])
    assert first["body"] == "- One.\n- Two."
    assert [first["body"][r["start"] : r["end"]] for r in first["ranges"]] == ["One.", "Two."]
    assert first["chunk_ids"] == ["a", "b"] and second["chunk_ids"] == ["a"]
    assert third == {
        "key": "conflicts",
        "body": "",
        "not_found": True,
        "reason": "nothing_found",
        "chunk_ids": [],
    }


def test_a_sentence_without_a_link_brings_every_cited_passage_into_the_check() -> None:
    text = "## Differences\n- One.\n- Two.\n## In common\n"
    first, second, _ = split_report(
        COMPARE, answer=text, ranges=[_range(text, "Two.", "b")], cited=["a", "b"]
    )
    assert first["chunk_ids"] == ["b", "a"]
    assert second["reason"] == "nothing_found"  # a heading with no text below it


def test_an_answer_without_headings_is_one_section() -> None:
    text = "Both allow it [1].\nBoth limit it [2]."
    (only,) = split_report(COMPARE, answer=text, ranges=None, cited=["a", "b"])
    assert only["key"] == OVERVIEW and only["body"] == text and only["chunk_ids"] == ["a", "b"]
    assert only["ranges"] is None


def _section(key: str, body: str, chunks: list[str], **extra: Any) -> dict[str, Any]:
    return {
        "key": key,
        "body": body,
        "not_found": False,
        "reason": None,
        "citations": [{"chunk_id": chunk} for chunk in chunks],
        "sentence_sources": None,
        "confidence": {"score": 0.9},
        **extra,
    }


def test_the_report_has_one_list_of_sources() -> None:
    linked = [{"start": 0, "end": 4, "citation_numbers": [1]}]
    report = build_report(
        COMPARE,
        sections=[
            _section("differences", "One [1]. Two [2].", ["a", "b"]),
            _section(
                "similarities",
                "See [1].",
                ["b"],
                sentence_sources=linked,
                confidence={"score": 0.4},
            ),
            _section("conflicts", "", [], not_found=True, confidence={}),
        ],
        reading={"left_out": 2},
    )
    assert [item["chunk_id"] for item in report["citations"]] == ["a", "b"]
    first, second, third = report["report"]["sections"]
    assert first["body"] == "One [1]. Two [2]." and first["sources"] == [1, 2]
    # With sentence sources a bracketed number is text of the document and stays.
    assert second["body"] == "See [1]."
    assert second["sentence_sources"][0]["citation_numbers"] == [2] and second["sources"] == [2]
    assert third["not_found"] and "Contradictions" not in report["response"]
    assert report["confidence"] == {"score": 0.4} and report["report"]["left_out"] == 2


def test_a_report_without_findings_says_so() -> None:
    empty = _section("differences", "", [], not_found=True, confidence={})
    report = build_report(COMPARE, sections=[empty], reading={})
    assert report["not_found"] is True and report["confidence"] == {} and report["response"] == ""


def test_links_survive_a_round_trip_through_a_stored_step() -> None:
    text = "- One.\n- Two \U0001f600 more.\n- One."
    links = (
        SentenceLink("One.", ("a",)),
        SentenceLink("Two \U0001f600 more.", ("b",)),
        SentenceLink("One.", ()),
    )
    ranges = place_links(text, links)
    assert place_links(text, links_from_ranges(text, ranges)) == ranges


def test_weak_passages_are_left_out_but_never_the_first_two() -> None:
    hits = [candidate(DOC_OLD, str(uuid4()), score) for score in (0.8, 0.1, 0.5, 0.3)]
    assert [hit.similarity_score for hit in reading.worth_reading(hits)] == [0.8, 0.1, 0.5]
    assert reading.worth_reading([]) == []


def test_many_documents_share_the_passages(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "agent_workflow_max_passages", 24)
    assert [reading.passages_per_document(n) for n in (0, 1, 2, 6, 50)] == [12, 12, 12, 4, 2]


def test_the_best_matching_documents_are_read_when_too_many_are_chosen() -> None:
    documents: list[Any] = [SimpleNamespace(id=uuid4()) for _ in range(4)]
    hits = [candidate(str(documents[n].id), str(uuid4())) for n in (2, 0)]
    chosen = reading._best(documents, hits, 3)
    assert chosen == [documents[2], documents[0], documents[1]]
    assert reading._best(documents, hits, 4) == documents


@pytest.mark.asyncio
async def test_nothing_is_searched_when_no_document_may_be_read(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    search = FakeSearch({DOC_NEW: [candidate(DOC_NEW, CHUNK_NEW)]})

    class _Session:
        async def __aenter__(self) -> None: ...
        async def __aexit__(self, *_: Any) -> None: ...

    async def nothing(*_: Any, **__: Any) -> list[Any]:
        return []

    monkeypatch.setattr(reading, "load_search_exclusions", nothing)
    monkeypatch.setattr(DocumentReader, "_readable", nothing)
    reader = DocumentReader(
        documents=None,  # type: ignore[arg-type]
        retrieval=search,  # type: ignore[arg-type]
        session_factory=_Session,
    )
    found, tokens = await reader.read(
        principal=None,  # type: ignore[arg-type]
        organization_id=uuid4(),
        question="q",
        document_ids=[uuid4()],
    )
    assert found == {"documents": [], "passages": [], "left_out": 1} and tokens == 0
    assert search.questions == []


def test_workflow_runs_have_limits_and_their_own_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "agent_model_tool_timeout_ms", 60_000)
    budget = resolve_budget(None, workflow=True)
    assert budget.max_runtime_ms == 300_000
    assert budget.max_total_tokens == settings.agent_run_max_total_tokens
    request = AgentRuntimeRequest(
        objective="compare it", workflow_type="onboarding_faq_preparation"
    )
    assert select_mode(request).value == "summarize"


def test_other_tools_store_their_arguments_as_before() -> None:
    assert stored_arguments("search_documents", {"reading": 1}) == {"reading": 1}


def test_a_step_needs_an_organization() -> None:
    nobody = AuthenticatedPrincipal(
        user_id=str(uuid4()), organization_id=None, roles=["member"], auth_provider="app"
    )
    with pytest.raises(AuthorizationError):
        _organization(nobody)


def test_one_question_for_the_report_costs_less_than_one_per_section() -> None:
    """The passages are most of a prompt. Asked per section, they would be sent every time."""
    passage = "An employee may work remotely on two days a week with written approval. " * 20
    chunks = [
        PromptContextChunk(
            document_id=document, chunk_id=str(uuid4()), filename="Policy.pdf", page_number=1,
            text=passage,
        )
        for document in (DOC_OLD, DOC_NEW)
        for _ in range(12)
    ]  # fmt: skip

    def size(question: str) -> int:
        layout = PromptService().build_prompt_layout(
            question=question, chunks=chunks, not_found_answer="none"
        )
        return count_tokens(layout.prompt) + count_tokens(layout.system_message or "")

    once = size(report_question("Compare the rules", COMPARE))
    per_section = sum(
        size(f"Compare the rules\n\n{section.instruction}") for section in COMPARE.sections
    )
    assert once < per_section * 0.4


def test_call_arguments_keep_no_passages() -> None:
    call = ToolCall(
        run_id="run", tool_name="workflow_check_sources", organization_id="org", user_id="user",
        arguments={"reading": {"passages": [CHUNK_OLD]}, "drafts": ["x"], "workflow_type": "y"},
    )  # fmt: skip
    kept = stored_arguments(call.tool_name, call.arguments)
    assert kept == {
        "reading": "from_previous_step",
        "drafts": "from_previous_step",
        "workflow_type": "y",
    }


@pytest.mark.asyncio
async def test_nothing_found_means_an_empty_report_without_a_check() -> None:
    from app.domains.agents.services.workflows.tools import WorkflowToolService

    call = ToolCall(
        run_id="run", tool_name="workflow_check_sources", organization_id="org", user_id="user",
        arguments={"reading": {}, "drafts": [{"key": "questions", "not_found": True}]},
    )  # fmt: skip
    call.arguments["drafts"][0]["reason"] = "model_not_found"
    service = WorkflowToolService(
        reader=object(),  # type: ignore[arg-type]
        answers=object(),  # type: ignore[arg-type]
        session_factory=lambda: None,
    )
    found = await service.check_sources(call, None)  # type: ignore[arg-type]
    assert found["sections"][0]["reason"] == "model_not_found"
    assert found["debug"]["usage"]["total_tokens"] == 0


def test_a_task_without_documents_stops_with_a_clear_message() -> None:
    (read, *_) = build_plan(
        request=AgentRuntimeRequest(
            objective="Prepare it", workflow_type="onboarding_faq_preparation", document_ids=["x"]
        )
    )
    with pytest.raises(ValueError, match="No accessible indexed documents"):
        resolve_workflow_arguments(read, question="q", state=WorkflowState(), document_ids=[])


def test_weak_matches_are_offered_but_not_chosen_in_advance() -> None:
    from app.interfaces.http.agent_workflow_runs import suggested

    assert suggested([0.9, 0.3, 0.75, 0.5]) == [True, True, True, False]
    assert suggested([]) == []
