from __future__ import annotations

from uuid import uuid4

from app.domains.chat.services.citation_service import CitationContextChunk, CitationService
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


def test_blank_snippet_or_chunk_never_matches() -> None:
    service = CitationService()
    assert service._snippet_matches_chunk(snippet="   ", chunk_text=TEXT) is False
    assert service._snippet_matches_chunk(snippet="annual leave", chunk_text="  ") is False


def test_fuzzy_snippet_offsets_point_at_the_longest_matching_block() -> None:
    service = CitationService()
    exact = service._find_snippet_offsets(snippet="Twenty Days", chunk_text=TEXT)
    assert exact == (TEXT.lower().index("twenty days"), TEXT.lower().index("twenty days") + 11)
    # A near-miss still highlights the shared block.
    fuzzy = service._find_snippet_offsets(snippet="twenty days of paid leave", chunk_text=TEXT)
    assert fuzzy is not None
    start, end = fuzzy
    assert TEXT.lower()[start:end].startswith("twenty days of ")
    assert service._find_snippet_offsets(snippet="zzzzzzzzzzzz", chunk_text=TEXT) is None


def test_unmatched_snippet_has_no_offsets_on_the_citation() -> None:
    service = CitationService()
    c = chunk()
    built = service._build_response(chunk=c, text_snippet="completely unrelated words here")
    assert built.start_offset is None and built.end_offset is None
    located = service._build_response(chunk=c, text_snippet="twenty days")
    assert located.start_offset == TEXT.index("twenty days")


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
