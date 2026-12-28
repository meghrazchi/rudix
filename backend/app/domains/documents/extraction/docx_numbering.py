"""Styles and list numbering of a DOCX file: what heading a paragraph is, what number it has."""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

from docx.oxml.ns import qn

_LEVELS = 9
_PLACEHOLDER = re.compile(r"%([1-9])")
_HEADING = re.compile(r"heading ([1-9])", re.IGNORECASE)
_ROMAN = ((1000, "m"), (900, "cm"), (500, "d"), (400, "cd"), (100, "c"), (90, "xc"), (50, "l"),
          (40, "xl"), (10, "x"), (9, "ix"), (5, "v"), (4, "iv"), (1, "i"))  # fmt: skip
_BULLET = "\u2022"
# Above it a number is written in digits: the text of "m" for a start of a billion is endless.
_MAX_WRITTEN = 780


def value_of(element: Any) -> str | None:
    return None if element is None else element.get(qn("w:val"))


def _number(element: Any, default: int) -> int:
    value = value_of(element)
    return int(value) if value and value.isdecimal() else default


@dataclass(frozen=True)
class _Style:
    name: str
    parent: str | None
    properties: Any


class Styles:
    def __init__(self, root: Any) -> None:
        self._styles: dict[str | None, _Style] = {}
        for style in root.findall(qn("w:style")):
            key = style.get(qn("w:styleId"))
            self._styles[key] = _Style(
                name=value_of(style.find(qn("w:name"))) or "",
                parent=value_of(style.find(qn("w:basedOn"))),
                properties=style.find(qn("w:pPr")),
            )

    def name(self, key: str | None) -> str:
        style = self._styles.get(key)
        return style.name if style else ""

    def chain(self, key: str | None) -> Iterator[tuple[str, _Style]]:
        """The style and those it is based on; a circle in a damaged file ends."""
        seen = set()
        while key in self._styles and key is not None and key not in seen:
            seen.add(key)
            yield key, self._styles[key]
            key = self._styles[key].parent

    def heading_level(self, paragraph: Any, key: str | None) -> int | None:
        """1 for the title, 2 for a first heading, at most 6 in total."""
        own = paragraph.find(f"{qn('w:pPr')}/{qn('w:outlineLvl')}")
        if own is not None:
            return _outline(own)
        for _, style in self.chain(key):
            if style.name.casefold() == "title":
                return 1
            named = _HEADING.fullmatch(style.name)
            if named:
                return min(int(named[1]) + 1, 6)
            outline = (
                None if style.properties is None else style.properties.find(qn("w:outlineLvl"))
            )
            if outline is not None:
                return _outline(outline)
        return None


def _outline(element: Any) -> int | None:
    """Outline level 9 is body text."""
    level = _number(element, _LEVELS)
    return min(level + 2, 6) if level < _LEVELS else None


@dataclass(frozen=True)
class _Level:
    form: str
    pattern: str
    start: int
    style: str | None


class Numbering:
    """Counts the list items in document order, as Word does when it shows the file."""

    def __init__(self, root: Any | None, styles: Styles) -> None:
        self._styles = styles
        self._lists: dict[str | None, dict[int, _Level]] = {}
        self._used: dict[str | None, tuple[str | None, dict[int, int]]] = {}
        self._counts: dict[str | None, list[int | None]] = {}
        self._started: set[str | None] = set()
        if root is None:
            return
        for item in root.findall(qn("w:abstractNum")):
            self._lists[item.get(qn("w:abstractNumId"))] = {
                _index(level): _Level(
                    form=value_of(level.find(qn("w:numFmt"))) or "decimal",
                    pattern=value_of(level.find(qn("w:lvlText"))) or "",
                    start=_number(level.find(qn("w:start")), 1),
                    style=value_of(level.find(qn("w:pStyle"))),
                )
                for level in item.findall(qn("w:lvl"))
            }
        for item in root.findall(qn("w:num")):
            restarts = {
                _index(change): _number(change.find(qn("w:startOverride")), 1)
                for change in item.findall(qn("w:lvlOverride"))
                if change.find(qn("w:startOverride")) is not None
            }
            name = value_of(item.find(qn("w:abstractNumId")))
            self._used[item.get(qn("w:numId"))] = (name, restarts)

    def mark(self, paragraph: Any, style: str | None) -> str:
        """The number or bullet in front of the paragraph, empty without one."""
        number, level = self._place(paragraph, style)
        name, restarts = self._used.get(number, (None, {}))
        levels = self._lists.get(name, {})
        if level not in levels:
            return ""
        counts = self._counts.setdefault(name, [None] * _LEVELS)
        if restarts and number not in self._started:
            for index, start in restarts.items():
                counts[index] = start - 1
        self._started.add(number)
        before = counts[level]
        counts[level] = levels[level].start if before is None else before + 1
        counts[level + 1 :] = [None] * (_LEVELS - level - 1)
        if levels[level].form == "bullet":
            return _BULLET
        if levels[level].form == "none":
            return ""

        def shown(match: re.Match[str]) -> str:
            index = int(match[1]) - 1
            used = levels.get(index)
            if used is None:
                return ""
            count = counts[index]
            return _written(used.start if count is None else count, used.form)

        return _PLACEHOLDER.sub(shown, levels[level].pattern).strip()

    def _place(self, paragraph: Any, style: str | None) -> tuple[str | None, int]:
        """List and level of the paragraph itself or, without one, of its style."""
        own = paragraph.find(f"{qn('w:pPr')}/{qn('w:numPr')}")
        level = None if own is None else own.find(qn("w:ilvl"))
        if own is not None and own.find(qn("w:numId")) is not None:
            return value_of(own.find(qn("w:numId"))), min(_number(level, 0), _LEVELS - 1)
        for key, item in self._styles.chain(style):
            found = None if item.properties is None else item.properties.find(qn("w:numPr"))
            number = None if found is None else value_of(found.find(qn("w:numId")))
            if found is None or number is None:
                continue
            levels = self._lists.get(self._used.get(number, (None, {}))[0], {})
            linked = next((index for index, item in levels.items() if item.style == key), None)
            default = _number(found.find(qn("w:ilvl")), 0) if linked is None else linked
            return number, min(_number(level, default), _LEVELS - 1)
        return None, 0


def _index(element: Any) -> int:
    value = element.get(qn("w:ilvl")) or "0"
    return min(int(value), _LEVELS - 1) if value.isdecimal() else 0


def _written(count: int, form: str) -> str:
    if form in ("lowerLetter", "upperLetter") and 0 < count <= _MAX_WRITTEN:
        letter = chr(ord("a") + (count - 1) % 26) * ((count - 1) // 26 + 1)
        return letter if form == "lowerLetter" else letter.upper()
    if form in ("lowerRoman", "upperRoman") and 0 < count <= _MAX_WRITTEN:
        text = ""
        for value, letters in _ROMAN:
            text += letters * (count // value)
            count %= value
        return text if form == "lowerRoman" else text.upper()
    return f"{count:02d}" if form == "decimalZero" else str(count)
