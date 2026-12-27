from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from difflib import SequenceMatcher
from uuid import UUID

from app.domains.chat.schemas.chat import ChatCitationResponse
from app.domains.chat.services.llm_service import ParsedCitation
from app.domains.chat.services.page_label import real_page
from app.domains.chat.services.quote_finder import best_passage
from app.domains.documents.services.text_anchor import find_passage, fold

_MARKER_RE = re.compile(r"(\s?)\[(\d{1,3}(?:\s*,\s*\d{1,3})*)\]")
Span = tuple[int, int]
_QUOTE_RE = re.compile(r"[\"“”'`]{1}([^\"“”'`]{8,400})[\"“”'`]{1}")


@dataclass(frozen=True)
class CitationContextChunk:
    document_id: UUID
    chunk_id: UUID
    filename: str
    page_number: int | None
    text: str
    similarity_score: float
    original_rank: int | None = None
    rerank_score: float | None = None
    rerank_rank: int | None = None
    final_rank: int | None = None


@dataclass(frozen=True)
class CitationBuildResult:
    citations: list[ChatCitationResponse]
    model_citation_count: int
    accepted_model_citation_count: int
    used_fallback: bool
    validation_score: float
    invalid_chunk_id_count: int
    metadata_mismatch_count: int
    snippet_mismatch_count: int
    # For each citation the model listed: its number after validation, None when it was dropped.
    marker_numbers: tuple[int | None, ...] = ()


def renumber_markers(answer: str, marker_numbers: Sequence[int | None]) -> str:
    """``answer`` with its ``[2]`` markers pointing at the validated citation list.

    Markers count the citations the model listed. Dropping an unknown or repeated one moves
    the rest, and the text would then point at another source. Markers of dropped citations
    are removed; brackets with other numbers are text and stay.
    """
    if list(marker_numbers) == list(range(1, len(marker_numbers) + 1)):
        return answer

    def replace(match: re.Match[str]) -> str:
        numbers = [int(part) for part in match.group(2).split(",")]
        if any(not 1 <= number <= len(marker_numbers) for number in numbers):
            return match.group()
        kept = [marker_numbers[number - 1] for number in numbers]
        shown = list(dict.fromkeys(str(number) for number in kept if number is not None))
        return f"{match.group(1)}[{', '.join(shown)}]" if shown else ""

    return _MARKER_RE.sub(replace, answer)


class CitationService:
    """Validates LLM citations against retrieved context and builds API-safe citations."""

    def __init__(
        self,
        *,
        max_text_snippet_chars: int = 400,
        fuzzy_match_threshold: float = 0.9,
    ) -> None:
        self.max_text_snippet_chars = max_text_snippet_chars
        self.fuzzy_match_threshold = fuzzy_match_threshold

    def _quote_span(self, quote: str, chunk_text: str) -> tuple[int, int] | None:
        """Where ``quote`` stands in the chunk. A nearly verbatim quote counts as the sentence
        it was taken from, so the citation always shows words of the source."""
        exact = find_passage(chunk_text, quote)
        if exact is not None:
            return exact
        needle, haystack = fold(quote).text, fold(chunk_text).text
        if not needle:
            return None
        matcher = SequenceMatcher(None, needle, haystack, autojunk=False)
        size = matcher.find_longest_match(0, len(needle), 0, len(haystack)).size
        if size / len(needle) < self.fuzzy_match_threshold:
            return None
        return best_passage(chunk_text, quote, max_chars=self.max_text_snippet_chars)

    def _extract_answer_quotes(self, answer: str) -> list[str]:
        return [
            match.group(1).strip() for match in _QUOTE_RE.finditer(answer) if match.group(1).strip()
        ]

    def _supporting_span(self, chunk_text: str, answer: str, question: str) -> Span | None:
        """The passage of the chunk the answer rests on. A short answer ("20 days") only says
        enough together with its question."""
        limit = self.max_text_snippet_chars
        return best_passage(chunk_text, answer, max_chars=limit) or (
            best_passage(chunk_text, f"{question.rstrip(' ?.')} {answer}", max_chars=limit)
            if question
            else None
        )

    def _build_response(
        self, *, chunk: CitationContextChunk, span: Span | None
    ) -> ChatCitationResponse:
        """``span`` is the quoted passage. Without one the start of the chunk is shown and no
        offsets are set, so nothing is marked as the evidence."""
        score = chunk.rerank_score if chunk.rerank_score is not None else chunk.similarity_score
        if span is not None:
            start, end = span[0], min(span[1], span[0] + self.max_text_snippet_chars)
            snippet = chunk.text[start:end].rstrip()
            span = start, start + len(snippet)
        else:
            snippet = chunk.text[: self.max_text_snippet_chars].strip()
        start_offset, end_offset = span if span is not None else (None, None)
        return ChatCitationResponse(
            document_id=str(chunk.document_id),
            chunk_id=str(chunk.chunk_id),
            filename=chunk.filename,
            page_number=chunk.page_number,
            score=score,
            similarity_score=chunk.similarity_score,
            original_rank=chunk.original_rank,
            rerank_score=chunk.rerank_score,
            rerank_rank=chunk.rerank_rank,
            final_rank=chunk.final_rank,
            text_snippet=snippet,
            start_offset=start_offset,
            end_offset=end_offset,
        )

    @staticmethod
    def _clamp_score(value: float) -> float:
        return max(0.0, min(1.0, round(value, 4)))

    def _compute_validation_score(
        self,
        *,
        model_citation_count: int,
        accepted_model_citation_count: int,
        metadata_mismatch_count: int,
        snippet_checks_count: int,
        snippet_valid_count: int,
        used_fallback: bool,
    ) -> float:
        if model_citation_count == 0:
            return 0.9 if used_fallback else 1.0

        id_ratio = accepted_model_citation_count / model_citation_count
        metadata_ratio = (
            1.0
            if accepted_model_citation_count == 0
            else max(0.0, 1 - (metadata_mismatch_count / accepted_model_citation_count))
        )
        snippet_ratio = (
            1.0
            if snippet_checks_count == 0
            else max(0.0, snippet_valid_count / snippet_checks_count)
        )
        score = (0.6 * id_ratio) + (0.2 * metadata_ratio) + (0.2 * snippet_ratio)
        if used_fallback:
            score = min(score, 0.9)
        return self._clamp_score(score)

    def build_citations(
        self,
        *,
        not_found: bool,
        answer: str,
        retrieved_chunks: list[CitationContextChunk],
        model_citations: Iterable[ParsedCitation],
        question: str = "",
    ) -> CitationBuildResult:
        if not_found or not retrieved_chunks:
            return CitationBuildResult(
                citations=[],
                model_citation_count=0,
                accepted_model_citation_count=0,
                used_fallback=False,
                validation_score=1.0,
                invalid_chunk_id_count=0,
                metadata_mismatch_count=0,
                snippet_mismatch_count=0,
            )

        citation_candidates = list(model_citations)
        model_citation_count = len(citation_candidates)
        allowed_by_chunk_id = {str(chunk.chunk_id): chunk for chunk in retrieved_chunks}
        answer_quotes = self._extract_answer_quotes(answer)

        built_citations: list[ChatCitationResponse] = []
        # Number of each accepted chunk's citation, and of each citation the model listed.
        number_by_chunk_id: dict[str, int] = {}
        marker_numbers: list[int | None] = []
        accepted_model_citation_count = 0
        invalid_chunk_id_count = 0
        metadata_mismatch_count = 0
        snippet_mismatch_count = 0
        snippet_checks_count = 0

        for model_citation in citation_candidates:
            chunk = allowed_by_chunk_id.get(model_citation.chunk_id)
            if chunk is None:
                invalid_chunk_id_count += 1
                marker_numbers.append(None)
                continue
            known = number_by_chunk_id.get(model_citation.chunk_id)
            if known is not None:
                marker_numbers.append(known)
                continue
            number = len(number_by_chunk_id) + 1
            number_by_chunk_id[model_citation.chunk_id] = number
            marker_numbers.append(number)
            accepted_model_citation_count += 1

            if model_citation.filename and model_citation.filename != chunk.filename:
                metadata_mismatch_count += 1
            # Without a real page the prompt names none, so there is nothing to compare.
            page_number = real_page(chunk.filename, chunk.page_number)
            if (
                page_number is not None
                and model_citation.page_number is not None
                and model_citation.page_number != page_number
            ):
                metadata_mismatch_count += 1

            quoted = (model_citation.text_snippet or "").strip()
            span = self._quote_span(quoted, chunk.text) if quoted else None
            if quoted:
                snippet_checks_count += 1
                if span is None:
                    snippet_mismatch_count += 1
            else:
                for quote in answer_quotes:
                    span = self._quote_span(quote, chunk.text)
                    if span is not None:
                        snippet_checks_count += 1
                        break
            if span is None:
                span = self._supporting_span(chunk.text, answer, question)
            built_citations.append(self._build_response(chunk=chunk, span=span))
        snippet_valid_count = snippet_checks_count - snippet_mismatch_count

        used_fallback = False
        if not built_citations:
            # The model named no usable chunk. Cite the chunks that do support the answer; a
            # chunk that was only retrieved is not a source of it. When none can be told apart,
            # all are listed, without a marked passage.
            used_fallback = True
            spans = [
                (chunk, self._supporting_span(chunk.text, answer, question))
                for chunk in retrieved_chunks
            ]
            supported = [item for item in spans if item[1] is not None]
            built_citations = [
                self._build_response(chunk=chunk, span=span) for chunk, span in supported or spans
            ]

        validation_score = self._compute_validation_score(
            model_citation_count=model_citation_count,
            accepted_model_citation_count=accepted_model_citation_count,
            metadata_mismatch_count=metadata_mismatch_count,
            snippet_checks_count=snippet_checks_count,
            snippet_valid_count=snippet_valid_count,
            used_fallback=used_fallback,
        )

        return CitationBuildResult(
            citations=built_citations,
            model_citation_count=model_citation_count,
            accepted_model_citation_count=accepted_model_citation_count,
            used_fallback=used_fallback,
            validation_score=validation_score,
            invalid_chunk_id_count=invalid_chunk_id_count,
            metadata_mismatch_count=metadata_mismatch_count,
            snippet_mismatch_count=snippet_mismatch_count,
            marker_numbers=() if used_fallback else tuple(marker_numbers),
        )
