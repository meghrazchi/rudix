"""Deterministic local retrieval for the precision benchmark: no network, no model.

``HashEmbedder`` stands in for an embedding model (hashed words and character trigrams with
inverse document frequency). ``keyword_rank`` follows the PostgreSQL search of the chat:
every question word must match, then (``relaxed``) any of them. Stemming is approximated by a
word prefix, so the numbers compare configurations; they are not production recall.
"""

from __future__ import annotations

import math
import re
import zlib
from collections import Counter
from collections.abc import Callable, Sequence

import numpy as np

Embedder = Callable[[Sequence[str], str], np.ndarray]

_WORD = re.compile(r"\w+")
_DIMENSIONS = 4096
_STEM = 6
_STOP = frozenset(
    "a an and are as at by does for from how if in is it many much of on or that the to what "
    "when which who with der die das und oder wie wird werden im in ist el la los las de y que "
    "se le les des et est en du".split()
)


def words(text: str) -> list[str]:
    return [w[:_STEM] for w in _WORD.findall(text.lower()) if w not in _STOP]


def _features(text: str) -> Counter[int]:
    found: Counter[int] = Counter()
    for word in words(text):
        found[zlib.crc32(word.encode()) % _DIMENSIONS] += 2
        padded = f"#{word}#"
        for at in range(len(padded) - 2):
            found[zlib.crc32(padded[at : at + 3].encode()) % _DIMENSIONS] += 1
    return found


class HashEmbedder:
    def __init__(self) -> None:
        self._idf = np.ones(_DIMENSIONS)

    def __call__(self, texts: Sequence[str], kind: str) -> np.ndarray:
        matrix = np.zeros((len(texts), _DIMENSIONS), dtype=np.float32)
        for row, text in enumerate(texts):
            for column, count in _features(text).items():
                matrix[row, column] = 1 + math.log(count)
        if kind == "passage":
            self._idf = np.log(1 + len(texts) / (1 + (matrix > 0).sum(axis=0)))
        matrix *= self._idf
        norms = np.linalg.norm(matrix, axis=1, keepdims=True)
        return np.asarray(matrix / np.maximum(norms, 1e-9))


class KeywordIndex:
    def __init__(self, texts: Sequence[str]) -> None:
        self._counts = [Counter(words(text)) for text in texts]

    def rank(self, question: str, top_k: int, *, relaxed: bool) -> list[int]:
        wanted = set(words(question))
        scored = []
        for index, counts in enumerate(self._counts):
            hits = [counts[word] for word in wanted if counts[word]]
            if hits and (relaxed or len(hits) == len(wanted)):
                complete = len(hits) == len(wanted)
                scored.append((complete, sum(1 + math.log(c) for c in hits), -index))
        return [-item[2] for item in sorted(scored, reverse=True)[:top_k]]
