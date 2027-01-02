"""The sources of one answer while it is made: its context blocks and its checked markers."""

from __future__ import annotations

from collections.abc import Sequence
from functools import cached_property

from app.domains.chat.services.answer_output import ParsedCitation
from app.domains.chat.services.sentence_sources import (
    ClaimVerdict,
    SentenceLink,
    SourceRange,
    link_sentences,
    links_from_ranges,
    marked_sentences,
)
from app.domains.chat.services.sentence_support import SourceText, SupportIndex
from app.domains.chat.services.source_markers import SourceMark


class AnswerSources:
    """The context blocks of one answer, in prompt order, and what its markers say."""

    def __init__(self, blocks: Sequence[SourceText]) -> None:
        self._blocks = tuple(blocks)
        self._marked: tuple[SentenceLink, ...] = ()

    @cached_property
    def _index(self) -> SupportIndex:
        return SupportIndex(self._blocks)

    def read_marks(
        self, answer: str, marks: Sequence[SourceMark], citations: Sequence[ParsedCitation]
    ) -> list[ParsedCitation]:
        """Keep the checked markers of a generated answer. Returns the model's citations and,
        behind them, the marked blocks it forgot to list (or that were cut off)."""
        self._marked = marked_sentences(
            answer,
            marks,
            blocks=[block.chunk_id for block in self._blocks],
            listed=[citation.chunk_id or "" for citation in citations],
            index=self._index,
        )
        listed = {citation.chunk_id for citation in citations}
        named = dict.fromkeys(chunk for link in self._marked for chunk in link.chunk_ids)
        missing = [ParsedCitation(chunk_id=chunk) for chunk in named if chunk not in listed]
        return [*citations, *missing]

    def carry(self, answer: str, ranges: Sequence[SourceRange]) -> None:
        """Take over what an earlier stage already found for the same text."""
        self._marked = links_from_ranges(answer, ranges)

    def link(
        self, answer: str, *, claims: Sequence[ClaimVerdict], cited: Sequence[str]
    ) -> tuple[SentenceLink, ...]:
        return link_sentences(
            answer, marked=self._marked, claims=claims, index=self._index, cited=cited
        )
