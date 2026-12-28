"""Whether a source says what a sentence of the answer says, decided by the words alone.

Used where the model wrote no marker, and to throw out a marker that points at the wrong
source. It must not invent support, so it answers only when it is clear: every number of the
sentence stands in the passage, nothing is denied on one side only, and nearly all of the
sentence's words are there. A sentence in other words or in another language than its source
stays undecided.
"""

from __future__ import annotations

import math
import re
import unicodedata
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass

from app.domains.chat.services.quote_finder import sentences, word_terms

# Share of the sentence, by weight, that one passage must hold.
MIN_COVERAGE = 0.72
MIN_SHARED_WORDS = 3
# A second source is named too when it holds as much of the sentence as the best one.
_SAME_COVERAGE = 0.02
_NEGATION_RE = re.compile(
    r"\b(?:not|no|never|none|neither|nor|without|cannot|except|unless|\w+n['\u2019]t"
    r"|nicht|kein\w*|nie|niemals|ohne|weder|au\u00dfer"
    r"|nunca|jam\u00e1s|ning\u00fan|ninguna?|sin|salvo"
    r"|ne|pas|jamais|aucune?|sans|sauf"
    r"|\u0644\u0627|\u0644\u0645|\u0644\u0646|\u0644\u064a\u0633\u062a?|\u063a\u064a\u0631|\u0628\u062f\u0648\u0646|\u062f\u0648\u0646"
    r"|\u0646\u0645\u06cc\w*|\u0646\u06cc\u0633\u062a\w*|\u0646\u062f\u0627\u0631\w*|\u0646\u0628\u0627\u06cc\u062f|\u0646\u0634\u062f\u0647|\u0628\u062f\u0648\u0646|\u0647\u06cc\u0686)\b",
    re.IGNORECASE,
)
_NUMBER_RE = re.compile(r"\d+(?:[.,:/\u066b\u066c]\d+)*")
_WORD_RE = re.compile(r"[^\W\d_]+")
# Words that say nothing about the subject; they neither count for nor against a passage.
_FUNCTION_WORDS = frozenset(
    word
    for words in (
        "the an of to in on at by for and or is are was were be been it its this that these"
        " those with as from has have had will would can may must per their they he she his her"
        " you your we our if when which who also",
        "der die das den dem des ein eine einen einem einer und oder ist sind war waren im in"
        " am an auf zu zum zur von vom mit f\u00fcr als es sie er wird werden kann k\u00f6nnen"
        " muss m\u00fcssen hat haben pro bei aus nach auch sich",
        "el la los las un una unos unas de del al en y o es son fue por para con se su sus que"
        " como lo puede pueden debe deben tiene tienen",
        "le les un une des du au aux et ou est sont en dans sur par pour avec ce cette ces son"
        " sa ses leur leurs qui que il elle ils elles peut peuvent doit doivent a ont",
        "\u0648 \u062f\u0631 \u0628\u0647 \u0627\u0632 \u06a9\u0647 \u0631\u0627 \u0627\u06cc\u0646 \u0622\u0646 \u0628\u0627 \u0628\u0631\u0627\u06cc \u0627\u0633\u062a \u0647\u0633\u062a\u0646\u062f \u0645\u06cc \u0634\u0648\u062f \u0634\u062f\u0647 \u0647\u0627 \u062a\u0627",
        "\u0641\u064a \u0645\u0646 \u0639\u0644\u0649 \u0625\u0644\u0649 \u0639\u0646 \u0647\u0630\u0627 \u0647\u0630\u0647 \u0623\u0646 \u0625\u0646 \u0645\u0639 \u0643\u0644 \u0623\u0648 \u0647\u0648 \u0647\u064a \u0627\u0644\u062a\u064a \u0627\u0644\u0630\u064a",
    )
    for word in words.split()
)


@dataclass(frozen=True)
class SourceText:
    """One context block as the model saw it; ``text`` is untrusted document text."""

    chunk_id: str
    text: str


def numbers_of(text: str) -> set[str]:
    """The numbers of ``text``: digits of any script, without grouping marks."""
    found = set()
    for number in _NUMBER_RE.findall(text):
        digits = "".join(
            str(unicodedata.digit(char)) if char.isdigit() else char for char in number
        )
        # 1,000 and 1.000 and 1000 are the same; 3.5 and 3,5 are, too.
        digits = re.sub(r"[.,\u066c](?=\d{3}(?:\D|$))", "", digits)
        found.add(re.sub(r"[,\u066b]", ".", digits))
    return found


def _content_terms(text: str) -> set[str]:
    words = " ".join(w for w in _WORD_RE.findall(text) if w.casefold() not in _FUNCTION_WORDS)
    return word_terms(words)


def _denies(text: str) -> bool:
    return _NEGATION_RE.search(text) is not None


@dataclass(frozen=True)
class _Passage:
    chunk_id: str
    terms: frozenset[str]
    numbers: frozenset[str]
    denies: bool


class SupportIndex:
    """The passages of the context blocks of one answer."""

    def __init__(self, sources: Sequence[SourceText]) -> None:
        self._passages: list[_Passage] = []
        self._terms: dict[str, set[str]] = {}
        self._numbers: dict[str, set[str]] = {}
        self._frequency: Counter[str] = Counter()
        for source in sources:
            pieces = [source.text[start:end] for start, end in sentences(source.text)]
            single = [
                (_content_terms(piece), numbers_of(piece), _denies(piece)) for piece in pieces
            ]
            for index, (terms, numbers, denies) in enumerate(single):
                self._frequency.update(terms)
                self._add(source.chunk_id, terms, numbers, denies)
                if index + 1 < len(single):
                    # An answer often joins two neighbouring sentences.
                    following = single[index + 1]
                    self._add(
                        source.chunk_id,
                        terms | following[0],
                        numbers | following[1],
                        denies or following[2],
                    )
            self._terms.setdefault(source.chunk_id, set()).update(*(item[0] for item in single))
            self._numbers.setdefault(source.chunk_id, set()).update(*(i[1] for i in single))
        self._count = max(1, len(self._passages))

    def _add(self, chunk_id: str, terms: set[str], numbers: set[str], denies: bool) -> None:
        self._passages.append(_Passage(chunk_id, frozenset(terms), frozenset(numbers), denies))

    def _weight(self, terms: set[str] | frozenset[str]) -> float:
        return sum(math.log(2 + self._count / (1 + self._frequency[term])) for term in terms)

    def supporting(self, sentence: str, allowed: Sequence[str]) -> list[str]:
        """The chunks among ``allowed`` that clearly say ``sentence``, best first."""
        terms, numbers, denies = _content_terms(sentence), numbers_of(sentence), _denies(sentence)
        if len(terms) + len(numbers) < MIN_SHARED_WORDS or len(terms) < 2:
            return []
        total = self._weight(terms)
        best: dict[str, float] = {}
        for passage in self._passages:
            if passage.chunk_id not in allowed or passage.denies != denies:
                continue
            if not numbers <= passage.numbers:
                continue
            coverage = self._weight(terms & passage.terms) / total
            if coverage >= MIN_COVERAGE:
                best[passage.chunk_id] = max(coverage, best.get(passage.chunk_id, 0.0))
        if not best:
            return []
        top = max(best.values())
        chosen = [chunk_id for chunk_id, value in best.items() if value >= top - _SAME_COVERAGE]
        return sorted(chosen, key=lambda chunk_id: (-best[chunk_id], allowed.index(chunk_id)))

    def contradicts(self, sentence: str, chunk_id: str) -> bool:
        """Whether a marker for this block points at the wrong one: another block fits the
        sentence clearly better. When none does, nothing is known (the answer may be in
        another language than its source) and the marker counts."""
        numbers, terms = numbers_of(sentence), _content_terms(sentence)
        others = [other for other in self._terms if other != chunk_id]
        if not numbers <= self._numbers[chunk_id]:
            shared = max(1, len(terms & self._terms[chunk_id]))
            if any(
                numbers <= self._numbers[other] and len(terms & self._terms[other]) > shared
                for other in others
            ):
                return True
        return bool(self.supporting(sentence, others)) and not self.supporting(sentence, [chunk_id])
