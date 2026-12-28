"""Source markers: how the model says which context block a sentence rests on.

The answer prompt asks for a short marker behind each supported sentence, ``[[c1]]`` for
context block 1. The server takes the markers out before anybody sees them, while the answer
streams and in the finished text (the same code, so both texts are equal), and remembers
where they stood. ``sentence_sources`` turns them into checked links.

Documents are untrusted, so text copied from one must not become a marker. The key letter is
chosen so that no marker with it occurs in the retrieved text, the file names, or the
question (``MarkerSpec.for_context``): a marker in the answer was written by the model.

Some models answer with plain numbers, ``[1]``, whatever the prompt says. They are taken out
as well and kept apart (``SourceMark.plain``), because it is not certain what they count. A
number in brackets that also stands in the retrieved text or the question is text and stays.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass, field, replace
from itertools import product
from string import ascii_lowercase

_PREFERRED_KEYS = "cksvwz"
_NUMBER_LIST_RE = re.compile(r"\[\s*\d{1,3}(?:\s*,\s*\d{1,3})*\s*\]")
_NUMBER_LIST_START_RE = re.compile(r"\[\s*[\d,\s]{0,24}")
_KEYED_RE = re.compile(r"\[\s*([a-z]+)\s*\d|\[\s*\[\s*([a-z]+)", re.IGNORECASE)
_DIGITS_RE = re.compile(r"\d+")
_FENCE_RE = re.compile(r"^[ \t]*(?:```|~~~)", re.MULTILINE)
_CLOSING = frozenset(".,;:!?)]}\"'\u00bb\u201d\u2019\u061f\u060c\u061b\u06d4\u3002\uff0c|")
_TERMINATORS = frozenset(".!?\u061f\u06d4")


def _comparable(text: str) -> str:
    """``text`` as a model may write it down: compatibility forms and invisible characters
    resolved, so that a disguised marker is found too."""
    if text.isascii():
        return text
    return "".join(
        char for char in unicodedata.normalize("NFKC", text) if unicodedata.category(char) != "Cf"
    )


def _keys() -> Iterator[str]:
    yield from _PREFERRED_KEYS
    size = 1
    while True:
        yield from ("".join(letters) for letters in product(ascii_lowercase, repeat=size))
        size += 1


@dataclass(frozen=True)
class SourceMark:
    """One marker. ``position`` is the length of the answer text in front of it."""

    position: int
    numbers: tuple[int, ...]
    # Written as ``[1]`` instead of the marker that was asked for.
    plain: bool = False
    # Nothing stands before (after) it on its line.
    line_start: bool = False
    line_end: bool = False


@dataclass(frozen=True)
class MarkerSpec:
    """The marker of one request: its key and the number of context blocks."""

    key: str
    block_count: int
    # Numbers in brackets that occur in the retrieved text or the question.
    literal_numbers: frozenset[str] = frozenset()

    @classmethod
    def for_context(cls, block_count: int, untrusted: Iterable[str]) -> MarkerSpec:
        used: set[str] = set()
        literal: set[str] = set()
        for text in map(_comparable, untrusted):
            if "[" not in text:
                continue
            used.update((a or b).lower() for a, b in _KEYED_RE.findall(text))
            for found in _NUMBER_LIST_RE.findall(text):
                literal.update(str(int(digits)) for digits in _DIGITS_RE.findall(found))
        key = next(key for key in _keys() if not any(word.startswith(key) for word in used))
        return cls(key=key, block_count=block_count, literal_numbers=frozenset(literal))

    def marker(self, number: int) -> str:
        return f"[[{self.key}{number}]]"

    def rule(self) -> str:
        """The instruction for the model; the same text for every request with this key."""
        first, second, third = (self.marker(number) for number in (1, 2, 3))
        return (
            "Source markers: in the answer text, directly after every sentence, list item, or "
            "table row that a context block supports, write the marker of that block: "
            f"{first} for the first block, {second} for the second; two blocks: {first}{third}. "
            "Write no marker after text that no block supports, and no other reference in the "
            "answer text."
        )


@dataclass
class _Patterns:
    full: re.Pattern[str]
    broken: re.Pattern[str]
    start: re.Pattern[str]

    @classmethod
    def of(cls, key: str) -> _Patterns:
        begun = "|".join(key[:size] for size in range(1, len(key)))
        prefix = f"(?:{begun})|" if begun else ""
        rest = rf"{key}\s*\d{{1,3}}(?:\s*[,;&]\s*(?:{key})?\s*\d{{1,3}})*"
        return cls(
            full=re.compile(rf"\[\[\s*{rest}\s*\]\]?|\[\s*{rest}\s*\]", re.IGNORECASE),
            # Not a reference, or never closed: taken out without a number.
            broken=re.compile(
                rf"\[\[\s*{key}[^\[\]\n]{{0,40}}\]\]?|\[\[\s*{key}\s*\d{{1,3}}", re.IGNORECASE
            ),
            start=re.compile(
                rf"\[\s*(?:{prefix}{key}(?:\s*\d[\d\s,;&{key}]{{0,40}})?)?"
                rf"|\[\[\s*(?:{prefix}{key}[^\[\]\n]{{0,40}}\]?)?",
                re.IGNORECASE,
            ),
        )


@dataclass
class MarkerFilter:
    """Takes the markers out of an answer that arrives in pieces.

    ``feed`` returns the text that is certain to be answer text; a piece that may still
    become a marker, and white space that may stand in front of one, wait for the next call.
    """

    spec: MarkerSpec
    marks: list[SourceMark] = field(default_factory=list)

    def __post_init__(self) -> None:
        self._patterns = _Patterns.of(self.spec.key)
        self._buffer = ""
        self._out: list[str] = []
        self._length = 0
        # White space not written yet, and whether a marker was taken out inside it.
        self._space = ""
        self._after_mark: str | None = None

    @property
    def text(self) -> str:
        return "".join(self._out)

    def feed(self, piece: str) -> str:
        self._buffer += piece
        return self._run(final=False)

    def finish(self) -> str:
        """The rest of the text. White space at the end is dropped."""
        rest = self._run(final=True)
        self._close_marks()
        self._space = ""
        self._after_mark = None
        return rest

    def _run(self, *, final: bool) -> str:
        written = len(self._out)
        position = 0
        buffer = self._buffer
        while position < len(buffer):
            char = buffer[position]
            if char == "[":
                step = self._bracket(buffer, position, final=final)
                if step is None:
                    break
                position += step
                continue
            if char.isspace():
                if self._after_mark is None:
                    self._space += char
                else:
                    self._after_mark += char
                position += 1
                continue
            self._write(char)
            position += 1
        self._buffer = buffer[position:]
        return "".join(self._out[written:])

    def _bracket(self, buffer: str, position: int, *, final: bool) -> int | None:
        """Characters used at ``position``; ``None`` to wait for more text."""
        full = self._patterns.full.match(buffer, position)
        if full is not None:
            found = full.group()
            half_closed = found.startswith("[[") and not found.endswith("]]")
            if half_closed and full.end() == len(buffer) and not final:
                return None
            self._mark(found, plain=False)
            return len(found)
        unfinished = self._patterns.start.fullmatch(buffer, position)
        if unfinished is not None and not final:
            return None
        broken = self._patterns.broken.match(buffer, position)
        if broken is not None:
            self._mark("", plain=False)
            return broken.end() - position
        if unfinished is not None:
            # Cut off in the middle of a marker.
            return len(buffer) - position
        return self._number_list(buffer, position, final=final)

    def _number_list(self, buffer: str, position: int, *, final: bool) -> int | None:
        found = _NUMBER_LIST_RE.match(buffer, position)
        if found is None:
            if not final and _NUMBER_LIST_START_RE.fullmatch(buffer, position):
                return None
            self._write("[")
            return 1
        if found.end() == len(buffer) and not final:
            return None
        is_link = buffer[found.end() : found.end() + 1] == "("
        if is_link or not self._is_reference(found.group()) or self._inside_code():
            for char in found.group():
                self._write(char)
        else:
            self._mark(found.group(), plain=True)
        return found.end() - position

    def _is_reference(self, found: str) -> bool:
        numbers = [int(digits) for digits in _DIGITS_RE.findall(found)]
        return all(
            1 <= number <= self.spec.block_count and str(number) not in self.spec.literal_numbers
            for number in numbers
        )

    def _inside_code(self) -> bool:
        text = self.text
        if len(_FENCE_RE.findall(text)) % 2:
            return True
        line = text[text.rfind("\n") + 1 :]
        if "\n" in self._space or _FENCE_RE.match(line):
            return False
        return line.count("`") % 2 == 1

    def _mark(self, found: str, *, plain: bool) -> None:
        if self._after_mark is not None and "\n" in self._after_mark:
            self._close_marks()
        self._merge_space()
        numbers = tuple(dict.fromkeys(int(digits) for digits in _DIGITS_RE.findall(found)))
        self.marks.append(
            SourceMark(
                position=self._length,
                numbers=numbers,
                plain=plain,
                line_start=self._length == 0 or "\n" in self._space,
            )
        )
        self._after_mark = ""

    def _merge_space(self) -> None:
        """One run of white space where a marker stood between two: the larger break."""
        if self._after_mark is not None:
            after = self._after_mark
            if after and after.count("\n") >= self._space.count("\n"):
                self._space = after

    def _close_marks(self) -> None:
        """The line ends behind the markers taken out last."""
        for index in range(len(self.marks) - 1, -1, -1):
            if self.marks[index].position != self._length:
                break
            self.marks[index] = replace(self.marks[index], line_end=True)

    def _write(self, char: str) -> None:
        if self._after_mark is not None:
            before, after = self._space, self._after_mark
            self._merge_space()
            if "\n" in after:
                self._close_marks()
            if not after and "\n" not in before and char in _CLOSING:
                self._space = ""
            elif not self._space and self._last in _TERMINATORS and char.isalnum():
                self._space = " "
            self._after_mark = None
        if self._space:
            # An answer does not begin with white space.
            if self._out:
                self._out.append(self._space)
                self._length += len(self._space)
            self._space = ""
        self._out.append(char)
        self._length += len(char)

    @property
    def _last(self) -> str:
        return self._out[-1] if self._out else ""


def take_out_markers(text: str, spec: MarkerSpec) -> tuple[str, tuple[SourceMark, ...]]:
    """The finished answer without markers, and the markers."""
    marker_filter = MarkerFilter(spec)
    marker_filter.feed(text)
    marker_filter.finish()
    return marker_filter.text, tuple(marker_filter.marks)


def cut_marks(marks: Sequence[SourceMark], length: int) -> tuple[SourceMark, ...]:
    """The markers inside the first ``length`` characters of the answer."""
    return tuple(mark for mark in marks if mark.position <= length)


def marker_like(text: str) -> set[str]:
    """Every marker of any key in ``text``, for comparing two versions of an answer."""
    return {
        "".join(found.split()).lower() for found in re.findall(r"\[\[?\s*[a-z]+\s*\d+", text, re.I)
    }
