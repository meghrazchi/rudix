from __future__ import annotations

from uuid import uuid4

from app.domains.chat.schemas.chat import ChatCitationResponse
from app.domains.chat.services.citation_service import (
    CitationContextChunk,
    CitationService,
    renumber_markers,
)
from app.domains.chat.services.llm_service import ParsedCitation

TEXT = "Employees receive twenty days of annual leave per calendar year."


def chunk(text: str = TEXT) -> CitationContextChunk:
    return CitationContextChunk(
        document_id=uuid4(),
        chunk_id=uuid4(),
        filename="policy.pdf",
        page_number=4,
        text=text,
        similarity_score=0.9,
    )


def cite(c: CitationContextChunk, **kw: object) -> ParsedCitation:
    base: dict[str, object] = {
        "document_id": str(c.document_id),
        "chunk_id": str(c.chunk_id),
        "filename": c.filename,
        "page_number": c.page_number,
    }
    base.update(kw)
    return ParsedCitation(**base)  # type: ignore[arg-type]


def built(c: CitationContextChunk, **kw: object) -> ChatCitationResponse:
    answer, question = str(kw.pop("answer", "x")), str(kw.pop("question", ""))
    result = CitationService().build_citations(
        not_found=False,
        answer=answer,
        retrieved_chunks=[c],
        model_citations=[cite(c, **kw)],
        question=question,
    )
    return result.citations[0]


def quoted(citation: ChatCitationResponse, text: str = TEXT) -> str | None:
    if citation.start_offset is None:
        return None
    return text[citation.start_offset : citation.end_offset]


def test_quote_of_the_model_is_located_in_the_source() -> None:
    exact = built(chunk(), text_snippet="Twenty\n Days")
    assert quoted(exact) == exact.text_snippet == "twenty days"
    # A near miss shows the words of the source, not those of the model.
    near = built(chunk(), text_snippet="receive twenty days of annual leave per calendar yeer")
    assert quoted(near) == near.text_snippet == TEXT
    for unusable in ("--|--", "   ", "completely unrelated words here"):
        assert quoted(built(chunk(), text_snippet=unusable)) is None


def test_without_a_quote_the_supporting_sentence_is_found() -> None:
    text = f"The office opens at nine. {TEXT} Parking is free for guests."
    found = built(chunk(text), answer="You get twenty days of annual leave.")
    assert quoted(found, text) == TEXT
    # A short answer only says enough together with its question.
    short = built(
        chunk(text), answer="Twenty.", question="How many days of annual leave do employees get?"
    )
    assert quoted(short, text) == TEXT


def test_long_quotes_are_cut_and_keep_matching_offsets() -> None:
    text = "word " * 200
    long = built(chunk(text), text_snippet=text)
    assert long.text_snippet is not None and len(long.text_snippet) <= 400
    assert quoted(long, text) == long.text_snippet


def test_markers_follow_the_validated_citations() -> None:
    first, second = chunk(), chunk("Offices close at noon on Friday.")
    result = CitationService().build_citations(
        not_found=False,
        answer="",
        retrieved_chunks=[first, second],
        model_citations=[
            cite(first, chunk_id=str(uuid4())),
            cite(first),
            cite(first),
            cite(second),
        ],
    )
    assert result.marker_numbers == (None, 1, 1, 2)
    renumbered = renumber_markers(
        "A [1]. B [2, 3]. C [4]. In [2024] [9] [1,4].", result.marker_numbers
    )
    assert renumbered == "A. B [1]. C [2]. In [2024] [9] [2]."
    assert renumber_markers("A [1] [2].", (1, 2)) == "A [1] [2]."


def test_fallback_cites_only_chunks_that_support_the_answer() -> None:
    support, other = chunk(), chunk("Offices close at noon on Friday.")
    result = CitationService().build_citations(
        not_found=False,
        answer="Employees receive twenty days of annual leave.",
        retrieved_chunks=[other, support],
        model_citations=[],
    )
    assert [c.chunk_id for c in result.citations] == [str(support.chunk_id)]
    assert result.marker_numbers == ()


def test_duplicate_citations_of_one_chunk_are_counted_once() -> None:
    service = CitationService()
    c = chunk()
    result = service.build_citations(
        not_found=False,
        answer="Twenty days.",
        retrieved_chunks=[c],
        model_citations=[cite(c, text_snippet="twenty days"), cite(c, text_snippet="annual")],
    )
    assert result.model_citation_count == 2
    assert result.accepted_model_citation_count == 1
    assert len(result.citations) == 1
    assert result.citations[0].text_snippet == "twenty days"
    assert result.used_fallback is False


def test_no_model_citations_falls_back_to_retrieved_chunks_with_reduced_score() -> None:
    result = CitationService().build_citations(
        not_found=False,
        answer="Twenty days.",
        retrieved_chunks=[chunk()],
        model_citations=[],
    )
    assert result.used_fallback is True and len(result.citations) == 1
    assert result.validation_score == 0.9


def test_quoted_answer_text_supplies_a_missing_snippet() -> None:
    service = CitationService()
    c = chunk()
    result = service.build_citations(
        not_found=False,
        answer='The policy says "twenty days of annual leave" explicitly.',
        retrieved_chunks=[c],
        model_citations=[cite(c)],
    )
    assert result.citations[0].text_snippet == "twenty days of annual leave"
    assert result.snippet_mismatch_count == 0
    assert result.validation_score == 1.0
    # A quote absent from the chunk falls back to the chunk's leading text.
    other = service.build_citations(
        not_found=False,
        answer='He said "something entirely different" today.',
        retrieved_chunks=[c],
        model_citations=[cite(c)],
    )
    assert other.citations[0].text_snippet == TEXT
