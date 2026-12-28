"""How many supported sentences of an answer get the right source, without any model.

    PYTHONPATH=. python scripts/measure_sentence_sources.py [dev|held_out]

The examples hold an answer with the true source of every sentence. Recorded behaviours take
the place of the model: it writes the markers as asked (``obeys``), writes none
(``ignores``), writes plain ``[n]`` numbers (``plain``), or names a wrong block at every
third marker (``errs``). ``claims`` adds the verdicts of the grounded verifier to an answer
without markers. This shows what the server makes of an answer; how often a real model
writes a marker, or a wrong one, only a real model can show.
"""

from __future__ import annotations

import json
import re
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.domains.chat.services.answer_sentences import segment_at, segments
from app.domains.chat.services.sentence_sources import (
    SourceRange,
    link_sentences,
    marked_sentences,
    place_links,
)
from app.domains.chat.services.sentence_support import SourceText, SupportIndex
from app.domains.chat.services.source_markers import MarkerSpec, take_out_markers

FIXTURES = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "sentence_sources"
MODES = ("obeys", "ignores", "plain", "errs", "claims")
_TRUTH_RE = re.compile(r"\{\{([A-Z])\}\}")


@dataclass
class Score:
    """``right``: numbers equal to the truth. ``wrong``: any other number shown."""

    supported: int = 0
    right: int = 0
    wrong: int = 0

    def __add__(self, other: Score) -> Score:
        return Score(
            self.supported + other.supported, self.right + other.right, self.wrong + other.wrong
        )

    @property
    def recall(self) -> float:
        return self.right / self.supported if self.supported else 0.0

    @property
    def precision(self) -> float:
        shown = self.right + self.wrong
        return self.right / shown if shown else 1.0


@dataclass
class _Claim:
    claim_text: str
    support_status: str
    citation_indices: list[int]


def load(name: str) -> list[dict[str, Any]]:
    cases: list[dict[str, Any]] = json.loads((FIXTURES / f"{name}.json").read_text("utf-8"))
    return cases


def truth_of(case: dict[str, Any]) -> tuple[str, dict[int, set[str]]]:
    """The answer text, and the true sources by the position where a sentence starts."""
    parts = _TRUTH_RE.split(case["answer"])
    answer = "".join(parts[::2])
    found = segments(answer)
    truth: dict[int, set[str]] = {}
    length = 0
    for text, chunk in zip(parts[::2], [*parts[1::2], ""], strict=True):
        length += len(text)
        number = segment_at(found, length)
        if chunk and number is not None:
            truth.setdefault(found[number].start, set()).add(chunk)
    return answer, truth


def _written(case: dict[str, Any], mode: str, spec: MarkerSpec) -> str:
    blocks = list(case["chunks"])
    count = 0

    def marker(match: re.Match[str]) -> str:
        nonlocal count
        count += 1
        number = blocks.index(match.group(1)) + 1
        if mode in ("ignores", "claims"):
            return ""
        if mode == "plain":
            return f" [{number}]"
        if mode == "errs" and count % 3 == 0:
            number = number % len(blocks) + 1
        return spec.marker(number)

    return _TRUTH_RE.sub(marker, case["answer"])


def ranges_for(case: dict[str, Any], mode: str) -> tuple[str, tuple[SourceRange, ...]]:
    blocks = list(case["chunks"])
    spec = MarkerSpec.for_context(len(blocks), case["chunks"].values())
    answer, marks = take_out_markers(_written(case, mode, spec), spec)
    index = SupportIndex([SourceText(key, text) for key, text in case["chunks"].items()])
    marked = marked_sentences(answer, marks, blocks=blocks, listed=blocks, index=index)
    claims = [
        _Claim(text, "supported" if chunk else "unsupported", _numbers(blocks, chunk))
        for text, chunk in (case["claims"] if mode == "claims" else [])
    ]
    links = link_sentences(answer, marked=marked, claims=claims, index=index, cited=blocks)
    return answer, place_links(answer, links)


def _numbers(blocks: list[str], chunk: str | None) -> list[int]:
    return [blocks.index(chunk) + 1] if chunk else []


def score(case: dict[str, Any], mode: str) -> Score:
    expected, truth = truth_of(case)
    answer, ranges = ranges_for(case, mode)
    assert answer == expected, case["id"]
    utf16 = answer.encode("utf-16-le")
    shown = {
        len(utf16[: item.start * 2].decode("utf-16-le")): set(item.chunk_ids) for item in ranges
    }
    right = sum(1 for start, chunks in shown.items() if truth.get(start) == chunks)
    return Score(supported=len(truth), right=right, wrong=len(shown) - right)


def main(name: str, write: Callable[[str], object] = print) -> None:
    cases = load(name)
    for mode in MODES:
        total = sum((score(case, mode) for case in cases), Score())
        write(
            f"{name} {mode:8} supported={total.supported} right={total.right} "
            f"wrong={total.wrong} recall={total.recall:.0%} precision={total.precision:.0%}"
        )


if __name__ == "__main__":  # pragma: no cover
    main(sys.argv[1] if len(sys.argv) > 1 else "held_out")
