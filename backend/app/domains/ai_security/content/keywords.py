"""Keyword lists, linear in the text (R19-05).

Terms are whole words, in any case. Before the comparison a word is brought to one form: NFKC
(full-width letters, ligatures, separate accents), without format characters (zero-width
joiners, soft hyphens), and with one form of the Arabic and Persian letters that are typed
in several ways, without their vowel marks. In scripts that do not put spaces between words
(Chinese, Japanese, Thai, Lao, Burmese, Khmer), and in Korean, where particles are attached, a
term is found inside a run of characters. Every hit keeps its place in the original text.
"""

from __future__ import annotations

import re
import unicodedata
from bisect import bisect_left, bisect_right
from collections.abc import Iterator
from dataclasses import dataclass
from functools import lru_cache

# Scripts whose terms are searched as substrings.
_RUNS = (
    "\u0e00-\u0eff\u1000-\u109f\u1100-\u11ff\u1780-\u17ff\u3005-\u3007\u3040-\u30ff"
    "\u3130-\u318f\u31f0-\u31ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af\uf900-\ufaff"
    "\uff66-\uffdc\U00020000-\U0003ffff"
)


def _ranges(categories: frozenset[str]) -> str:
    """The characters of the categories, as the inside of a character class."""
    found = [code for code in range(0x10000) if unicodedata.category(chr(code)) in categories]
    parts: list[str] = []
    start = previous = found[0]
    for code in [*found[1:], 0x10FFFF]:
        if code != previous + 1:
            parts.append(re.escape(chr(start)) + "-" + re.escape(chr(previous)))
            start = code
        previous = code
    return "".join(parts)


_FORMAT = _ranges(frozenset({"Cf"})) + "\U000e0001-\U000e007f"
_ATTACHED = _ranges(frozenset({"Mn", "Mc"})) + _FORMAT
# A stretch of a script without spaces, or a word of any other script.
_TOKEN = re.compile(
    rf"(?P<run>[{_RUNS}][{_RUNS}{_ATTACHED}]*)"
    rf"|[^\W{_RUNS}](?:[^\W{_RUNS}]|[{_ATTACHED}])*"
)
_HAS_RUN = re.compile(f"[{_RUNS}]")
# One character with its marks: a Korean syllable in separate letters, or any other; the
# half-width voicing marks belong to the letter before.
_CLUSTER = re.compile(
    rf"[\u1100-\u115f][\u1160-\u11a7][\u11a8-\u11ff]?|.[{_ATTACHED}\uff9e\uff9f]*", re.DOTALL
)
_DROP = re.compile(f"[{_FORMAT}\u0610-\u061a\u0640\u064b-\u065f\u0670\u06d6-\u06ed]")
_LETTERS = str.maketrans(
    {
        **dict.fromkeys("\u064a\u0649\u0626\u06d2", "\u06cc"),  # yeh
        "\u0643": "\u06a9",  # kaf
        **dict.fromkeys("\u0629\u06c0\u06c1\u06be\u06d5", "\u0647"),  # heh
        **dict.fromkeys("\u0623\u0625\u0622\u0671", "\u0627"),  # alef
        "\u0624": "\u0648",  # waw
        **{chr(0x0660 + digit): str(digit) for digit in range(10)},
        **{chr(0x06F0 + digit): str(digit) for digit in range(10)},
    }
)
# Text between two tokens over which a term in such a script may continue (a line break).
_GAP = re.compile(r"\s*")


def normalized(word: str) -> str:
    """Not cached: the words of a document must not stay in memory."""
    if word.isascii():
        return word.casefold()
    composed = unicodedata.normalize("NFKC", _DROP.sub("", word))
    return unicodedata.normalize("NFKC", composed.translate(_LETTERS).casefold())


def tokenize(text: str) -> list[str]:
    return [word for match in _TOKEN.finditer(text) if (word := normalized(match.group()))]


@dataclass(frozen=True)
class _Terms:
    # First word to ``(all words, number of the term)``, the longest first.
    words: dict[str, list[tuple[tuple[str, ...], int]]]
    # ``(text, number of the term)`` of the terms that are searched inside a run.
    runs: tuple[tuple[str, int], ...]


@lru_cache(maxsize=256)
def _terms(terms: tuple[str, ...]) -> _Terms:
    words: dict[str, list[tuple[tuple[str, ...], int]]] = {}
    runs: list[tuple[str, int]] = []
    for number, term in enumerate(terms):
        parts = tuple(tokenize(term))
        if parts and _HAS_RUN.search(term):
            runs.append(("".join(parts), number))
        elif parts:
            words.setdefault(parts[0], []).append((parts, number))
    for candidates in words.values():
        candidates.sort(key=lambda item: -len(item[0]))  # the longest term wins
    return _Terms(words, tuple(runs))


@dataclass(frozen=True)
class _Word:
    text: str
    position: int
    start: int
    end: int


@dataclass(frozen=True)
class _Hit:
    position: int
    term: int
    start: int
    end: int


def _word_hits(terms: _Terms, words: list[_Word]) -> Iterator[_Hit]:
    index = 0
    while index < len(words):
        for wanted, number in terms.words.get(words[index].text, ()):
            last = index + len(wanted) - 1
            if last < len(words) and all(
                words[index + offset].text == word for offset, word in enumerate(wanted)
            ):
                first = words[index]
                yield _Hit(first.position, number, first.start, words[last].end)
                index = last
                break
        index += 1


class _Stream:
    """The normalized tokens as one string that knows where each character came from."""

    def __init__(self) -> None:
        self.parts: list[str] = []
        self.length = 0
        # Of every token: its place in the stream, the token, and, when normalization
        # changed it, the original offset of each character.
        self.starts: list[int] = []
        self.words: list[_Word] = []
        self.offsets: list[list[int] | None] = []

    def add(self, word: _Word, raw: str, *, joined: bool) -> None:
        if not joined:
            self.parts.append("\n")
            self.length += 1
        text, offsets = word.text, None
        if text != raw:
            text, offsets = "", []
            for cluster in _CLUSTER.finditer(raw):
                piece = normalized(cluster.group())
                text += piece
                offsets += [cluster.start()] * len(piece)
        self.starts.append(self.length)
        self.words.append(word)
        self.offsets.append(offsets)
        self.parts.append(text)
        self.length += len(text)

    def place(self, at: int) -> tuple[int, int]:
        """``(original offset, word position)`` of a character of the stream."""
        number = bisect_right(self.starts, at) - 1
        inside, word, offsets = at - self.starts[number], self.words[number], self.offsets[number]
        return word.start + (inside if offsets is None else offsets[inside]), word.position + inside

    def after(self, at: int) -> int:
        """The original offset behind a character of the stream."""
        number = bisect_right(self.starts, at) - 1
        inside, word, offsets = at - self.starts[number], self.words[number], self.offsets[number]
        if offsets is None:
            return word.start + inside + 1
        later = bisect_right(offsets, offsets[inside])
        return word.start + offsets[later] if later < len(offsets) else word.end

    def hits(self, terms: _Terms) -> list[_Hit]:
        text = "".join(self.parts)
        found: list[tuple[int, int, int]] = []
        for term, number in terms.runs:
            at = text.find(term)
            while at >= 0:
                found.append((at, -len(term), number))
                at = text.find(term, at + len(term))
        result: list[_Hit] = []
        end = 0
        for at, length, number in sorted(found):  # the longest term wins
            if at >= end:
                end = at - length
                start, position = self.place(at)
                result.append(_Hit(position, number, start, self.after(end - 1)))
        return result


def find_keywords(
    terms: tuple[str, ...], text: str, *, within_words: int | None = None
) -> list[tuple[int, int]]:
    """Spans of the hits. With ``within_words`` a hit needs a different term that near; a
    character of a script without spaces counts as one word."""
    wanted = _terms(terms)
    words: list[_Word] = []
    stream = _Stream() if wanted.runs and not text.isascii() else None
    position, end, after_run = 0, 0, False
    for match in _TOKEN.finditer(text):
        word = normalized(match.group())
        if not word:
            continue
        is_run = match["run"] is not None
        item = _Word(word, position, match.start(), match.end())
        if not is_run:
            words.append(item)
        if stream is not None:
            # A term may go on over a line break beside characters without spaces.
            near = _GAP.fullmatch(text, end, match.start()) is not None
            joined = match.start() == end or (near and (is_run or after_run))
            stream.add(item, match.group(), joined=joined and bool(stream.starts))
        position += len(word) if is_run else 1
        end, after_run = match.end(), is_run
    hits = list(_word_hits(wanted, words))
    if stream is not None and stream.starts:
        hits = sorted([*hits, *stream.hits(wanted)], key=lambda hit: (hit.start, hit.end))
    if within_words is None:
        return [(hit.start, hit.end) for hit in hits]
    positions = [hit.position for hit in hits]
    kept: list[tuple[int, int]] = []
    for hit in hits:
        first = bisect_left(positions, hit.position - within_words)
        last = bisect_right(positions, hit.position + within_words)
        if any(other.term != hit.term for other in hits[first:last]):
            kept.append((hit.start, hit.end))
    return kept
