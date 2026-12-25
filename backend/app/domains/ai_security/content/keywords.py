"""Keyword lists: whole words, any case, linear in the text (R19-05)."""

from __future__ import annotations

import re
from bisect import bisect_left, bisect_right
from functools import lru_cache

_WORD = re.compile(r"\w+")

_Index = dict[str, list[tuple[tuple[str, ...], int]]]


def tokenize(text: str) -> list[str]:
    return [match.group().casefold() for match in _WORD.finditer(text)]


@lru_cache(maxsize=256)
def _index(terms: tuple[str, ...]) -> _Index:
    index: _Index = {}
    for number, term in enumerate(terms):
        words = tuple(tokenize(term))
        index.setdefault(words[0], []).append((words, number))
    for candidates in index.values():
        candidates.sort(key=lambda item: -len(item[0]))  # the longest term wins
    return index


def find_keywords(
    terms: tuple[str, ...], text: str, *, within_words: int | None = None
) -> list[tuple[int, int]]:
    """Spans of the hits. With ``within_words`` a hit needs a different term that near."""
    index = _index(terms)
    words = [
        (match.group().casefold(), match.start(), match.end()) for match in _WORD.finditer(text)
    ]
    hits: list[tuple[int, int, int, int]] = []  # word position, term, start, end
    position = 0
    while position < len(words):
        for wanted, number in index.get(words[position][0], ()):
            last = position + len(wanted) - 1
            if last < len(words) and all(
                words[position + offset][0] == word for offset, word in enumerate(wanted)
            ):
                hits.append((position, number, words[position][1], words[last][2]))
                position = last
                break
        position += 1
    if within_words is None:
        return [(start, end) for _, _, start, end in hits]
    positions = [hit[0] for hit in hits]
    kept: list[tuple[int, int]] = []
    for place, number, start, end in hits:
        near = hits[
            bisect_left(positions, place - within_words) : bisect_right(
                positions, place + within_words
            )
        ]
        if any(other[1] != number for other in near):
            kept.append((start, end))
    return kept
