"""Which sentence of an answer is backed by which cited chunk.

Three witnesses, the strictest first:

1. the grounded verifier, when it ran: its verdict on a sentence wins, also when it found no
   support;
2. the source markers the model wrote (``source_markers``), unless the text of the marked
   block speaks against them;
3. the words: a cited chunk that clearly says the same (``sentence_support``).

A sentence none of them supports has no source. Links name chunks and carry the text of the
sentence, not its position, because later stages may remove or add sentences;
``place_links`` finds the positions in the final answer.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Protocol

from app.domains.chat.schemas.chat import SentenceSourceResponse
from app.domains.chat.services.answer_sentences import (
    Segment,
    segment_at,
    segments,
    sentence_key,
    utf16_length,
)
from app.domains.chat.services.sentence_support import SupportIndex
from app.domains.chat.services.source_markers import SourceMark

SENTENCE_SOURCES_KEY = "sentence_sources"
_BACKED = frozenset({"supported", "partially_supported", "conflicting"})
# A shorter statement of the verifier may stand in a sentence by chance.
_MIN_PART_CHARS = 12


@dataclass(frozen=True)
class SentenceLink:
    """A sentence of the answer (``sentence_key``) and the chunks that back it, if any."""

    key: str
    chunk_ids: tuple[str, ...] = ()


@dataclass(frozen=True)
class SourceRange:
    """``answer.slice(start, end)`` in JavaScript: positions count UTF-16 code units."""

    start: int
    end: int
    chunk_ids: tuple[str, ...]


class ClaimVerdict(Protocol):
    @property
    def claim_text(self) -> str: ...
    @property
    def support_status(self) -> str: ...
    @property
    def citation_indices(self) -> list[int]: ...


def _keyed(answer: str) -> list[tuple[Segment, str]]:
    return [
        (segment, sentence_key(answer[segment.start : segment.end])) for segment in segments(answer)
    ]


def _marked_segment(answer: str, found: list[Segment], mark: SourceMark) -> int | None:
    if mark.line_start and not mark.line_end:
        # In front of a sentence: it is not clear which one it belongs to.
        return None
    number = segment_at(found, mark.position)
    if number is None or found[number].kind == "heading":
        return None
    between = answer[found[number].end : mark.position]
    return None if any(char.isalnum() for char in between) else number


def _marked_chunks(
    mark: SourceMark,
    sentence: str,
    blocks: Sequence[str],
    listed: Sequence[str],
    index: SupportIndex,
) -> list[str]:
    chosen: list[str] = []
    for number in mark.numbers:
        block = blocks[number - 1] if 1 <= number <= len(blocks) else None
        if mark.plain:
            # ``[2]`` may count the context blocks or the citations the model listed.
            entry = listed[number - 1] if 1 <= number <= len(listed) else None
            if block != entry or block is None:
                options = [chunk for chunk in (entry, block) if chunk in blocks]
                chosen.extend(index.supporting(sentence, [c for c in options if c is not None]))
                continue
        if block is not None and not index.contradicts(sentence, block):
            chosen.append(block)
    return chosen


def marked_sentences(
    answer: str,
    marks: Sequence[SourceMark],
    *,
    blocks: Sequence[str],
    listed: Sequence[str],
    index: SupportIndex,
) -> tuple[SentenceLink, ...]:
    """Every sentence of the generated answer with the chunks its markers name.

    ``blocks`` are the chunks of the context blocks in prompt order, ``listed`` the chunks of
    the model's own citation list."""
    keyed = _keyed(answer)
    found = [segment for segment, _ in keyed]
    chunks: dict[int, list[str]] = defaultdict(list)
    for mark in marks:
        number = _marked_segment(answer, found, mark)
        if number is not None:
            sentence = answer[found[number].start : found[number].end]
            chunks[number].extend(_marked_chunks(mark, sentence, blocks, listed, index))
    return tuple(
        SentenceLink(key, tuple(dict.fromkeys(chunks[number])))
        for number, (_, key) in enumerate(keyed)
    )


class _Carried:
    """The chunks of a sentence in an earlier version of the answer. A sentence that occurs
    more than once is told apart by its order, while all of them are still there."""

    def __init__(self, links: Sequence[SentenceLink], keys: Sequence[str]) -> None:
        self._links: dict[str, list[tuple[str, ...]]] = defaultdict(list)
        for link in links:
            self._links[link.key].append(link.chunk_ids)
        self._keys = list(keys)
        self._used: dict[str, int] = defaultdict(int)

    def next(self, key: str) -> tuple[str, ...]:
        found = self._links.get(key)
        if not found:
            return ()
        position = self._used[key]
        self._used[key] += 1
        if self._keys.count(key) == len(found):
            return found[position]
        return found[0] if len(set(found)) == 1 else ()


def _verdict(
    key: str, claims: Sequence[tuple[str, ClaimVerdict]], cited: Sequence[str]
) -> tuple[str, ...] | None:
    """The chunks the verifier names for a sentence; ``None`` when it did not judge it."""
    sentence = key.casefold()
    judged = [
        claim
        for text, claim in claims
        if text == sentence
        or (len(text) >= _MIN_PART_CHARS and text in sentence)
        or (len(sentence) >= _MIN_PART_CHARS and sentence in text)
    ]
    if not judged:
        return None
    backed = [claim for claim in judged if claim.support_status in _BACKED]
    numbers = [number for claim in backed for number in claim.citation_indices]
    if backed and not numbers:
        # Supported, but the verifier does not say by which citation.
        return None
    return tuple(dict.fromkeys(cited[n - 1] for n in numbers if 1 <= n <= len(cited)))


def link_sentences(
    answer: str,
    *,
    marked: Sequence[SentenceLink],
    claims: Sequence[ClaimVerdict],
    index: SupportIndex,
    cited: Sequence[str],
) -> tuple[SentenceLink, ...]:
    """Every sentence of ``answer`` with the cited chunks that back it."""
    keyed = _keyed(answer)
    carried = _Carried(marked, [key for _, key in keyed])
    judged = [(sentence_key(claim.claim_text).casefold(), claim) for claim in claims]
    judged = [item for item in judged if item[0]]
    links = []
    for segment, key in keyed:
        chunks = carried.next(key)
        if segment.kind == "heading":
            chunks = ()
        else:
            verdict = _verdict(key, judged, cited)
            if verdict is not None:
                chunks = verdict
            elif not chunks:
                sentence = answer[segment.start : segment.end]
                chunks = tuple(index.supporting(sentence, cited))
        links.append(SentenceLink(key, tuple(chunk for chunk in chunks if chunk in cited)))
    return tuple(links)


def place_links(answer: str, links: Sequence[SentenceLink]) -> tuple[SourceRange, ...]:
    """The positions of the backed sentences in the final answer."""
    keyed = _keyed(answer)
    carried = _Carried(links, [key for _, key in keyed])
    ranges = []
    offset = position = 0
    for segment, key in keyed:
        chunks = carried.next(key)
        if not chunks:
            continue
        start = offset + utf16_length(answer[position : segment.start])
        end = start + utf16_length(answer[segment.start : segment.end])
        offset, position = end, segment.end
        ranges.append(SourceRange(start, end, chunks))
    return tuple(ranges)


def links_from_ranges(answer: str, ranges: Sequence[SourceRange]) -> tuple[SentenceLink, ...]:
    """The links behind ``place_links(answer, links)``, for a later stage that checks the same
    text again."""
    chunks = {item.start: item.chunk_ids for item in ranges}
    return tuple(
        SentenceLink(key, chunks.get(utf16_length(answer[: segment.start]), ()))
        for segment, key in _keyed(answer)
    )


def stored_ranges(answer: str, ranges: Sequence[SourceRange]) -> dict[str, Any]:
    """What is kept with the message. The length tells later whether it is still this text."""
    return {
        "length": utf16_length(answer),
        "ranges": [
            {"start": item.start, "end": item.end, "chunk_ids": list(item.chunk_ids)}
            for item in ranges
        ],
    }


def read_ranges(answer: str, metadata: Mapping[str, Any] | None) -> tuple[SourceRange, ...] | None:
    """The ranges stored with a message; ``None`` when there are none for this text."""
    stored = (metadata or {}).get(SENTENCE_SOURCES_KEY)
    if not isinstance(stored, dict) or stored.get("length") != utf16_length(answer):
        return None
    try:
        return tuple(
            SourceRange(int(item["start"]), int(item["end"]), tuple(map(str, item["chunk_ids"])))
            for item in stored["ranges"]
        )
    except (KeyError, TypeError, ValueError):
        return None


def numbered(
    ranges: Sequence[SourceRange] | None, cited: Sequence[str | None]
) -> list[SentenceSourceResponse] | None:
    """Ranges with the numbers of ``cited``, the citation list the reader gets. A source that
    is not in it (any more) has no number."""
    if ranges is None:
        return None
    number_of: dict[str, int] = {}
    for number, chunk_id in enumerate(cited, start=1):
        if chunk_id is not None:
            number_of.setdefault(str(chunk_id), number)
    result: list[SentenceSourceResponse] = []
    for item in ranges:
        numbers = sorted(number_of[chunk] for chunk in item.chunk_ids if chunk in number_of)
        if numbers:
            result.append(
                SentenceSourceResponse(start=item.start, end=item.end, citation_numbers=numbers)
            )
    return result
