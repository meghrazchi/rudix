"""The sentence of a cited chunk that an answer rests on, found on the server.

The model names the chunk only (asking it for quotes costs output tokens, and it can invent
them). The sentences of the chunk are compared with each sentence of the answer by their
shared words, rare words and numbers counting more. No clear winner means no quote.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from collections.abc import Iterator

from app.domains.documents.services.text_anchor import fold_char

# A sentence ends at a terminator before white space, at an empty line, or before a line that
# starts a list item or a table row. A single line break is only a wrapped line.
_BREAK_RE = re.compile(
    r"(?<=[.!?\u061f\u06d4\u3002\uff01\uff1f])[\"'\u201d\u00bb)\]]*\s+"
    r"|(?<=[\u3002\uff01\uff1f])"
    r"|\n\s*\n\s*"
    r"|\n(?=\s*(?:[-*\u2022\u25cf\u25aa|]|\d{1,3}[.)]\s))"
)
# "No. 5", "Dr. Smith", "e.g. this", "z. B. so", "3. Leave": not the end of a sentence.
_ABBREVIATION_RE = re.compile(
    r"(?:^|[\s(])(?:[^\W\d_]|no|nr|dr|mr|mrs|ms|prof|art|abs|sec|fig|vs|etc|bzw|ca|approx"
    r"|inc|ltd|e\.g|i\.e|z\.b|d\.h|num|p\.ej|sr|sra|av|cf|st)\.$|^\s*\d{1,3}\.$",
    re.IGNORECASE,
)
_WORD_RE = re.compile(r"[^\W_]+(?:[.,:/][^\W_]+)*")
_CJK_RE = re.compile(r"[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]")
_STEM_CHARS = 6
_NUMBER_WEIGHT = 2.0
MIN_SHARED_WORDS = 2
MIN_SHARE = 0.3


def word_terms(text: str) -> set[str]:
    """The words of ``text`` without case, accents, and most endings; numbers whole."""
    terms: set[str] = set()
    for word in _WORD_RE.findall(text):
        folded = "".join(fold_char(char) for char in word)
        if _CJK_RE.search(folded):
            terms.update(folded[i : i + 2] for i in range(max(1, len(folded) - 1)))
        elif any(char.isdigit() for char in folded):
            terms.add(folded)
        elif len(folded) > 1:
            terms.add(folded[:_STEM_CHARS])
    return terms


def sentences(text: str) -> Iterator[tuple[int, int]]:
    """Offsets of the sentences of ``text`` without surrounding white space."""
    start = 0
    ends: list[tuple[int, int]] = []
    for match in _BREAK_RE.finditer(text):
        if "\n\n" not in match.group() and _ABBREVIATION_RE.search(text[start : match.start()]):
            continue
        ends.append((match.start(), match.end()))
        start = match.end()
    start = 0
    for end, following in [*ends, (len(text), len(text))]:
        piece = text[start:end]
        if piece.strip():
            begin = start + len(piece) - len(piece.lstrip())
            yield begin, begin + len(piece.strip())
        start = following


def _weight(terms: set[str], frequency: Counter[str], count: int) -> float:
    return sum(
        (_NUMBER_WEIGHT if any(c.isdigit() for c in term) else 1.0)
        * math.log(1 + count / max(1, frequency[term]))
        for term in terms
    )


def best_passage(text: str, claim: str, *, max_chars: int = 400) -> tuple[int, int] | None:
    """Offsets of the sentence (or two adjacent ones) of ``text`` that supports ``claim``."""
    spans = list(sentences(text))
    terms = [word_terms(text[start:end]) for start, end in spans]
    frequency = Counter(term for sentence in terms for term in sentence)
    count = len(spans)
    best: tuple[float, int, set[str]] | None = None
    for claim_start, claim_end in sentences(claim):
        wanted = word_terms(claim[claim_start:claim_end])
        for index, sentence in enumerate(terms):
            shared = sentence & wanted
            if len(shared) < MIN_SHARED_WORDS:
                continue
            weight = _weight(shared, frequency, count)
            share = weight / _weight(sentence, frequency, count)
            if share < MIN_SHARE and weight < 0.5 * _weight(wanted, frequency, count):
                continue
            score = weight * math.sqrt(share)
            if best is None or score > best[0]:
                best = (score, index, wanted)
    if best is None:
        return None
    _, index, wanted = best
    start, end = spans[index]
    missing = wanted - terms[index]
    extra = [
        (_weight(terms[other] & missing, frequency, count), other)
        for other in (index - 1, index + 1)
        if 0 <= other < count
    ]
    gain, other = max(extra, default=(0.0, index))
    covered = _weight(terms[index] & wanted, frequency, count)
    joined = min(start, spans[other][0]), max(end, spans[other][1])
    if gain >= 0.6 * covered and joined[1] - joined[0] <= max_chars:
        start, end = joined
    if end - start > max_chars:
        cut = text.rfind(" ", start, start + max_chars)
        end = cut if cut > start else start + max_chars
    return start, end
