"""Pages to structure blocks: headings, paragraphs, items, table rows, messages, code.

Works on plain page text (native PDF, OCR, DOCX, TXT) with line and character rules only, in
one pass. Every block keeps its page and the character range it came from. When a rule is
not sure the text stays a paragraph. Block text is never logged.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass

from app.domains.documents.chunking.protocol import PageLike
from app.domains.documents.chunking.source_map import Span
from app.domains.documents.chunking.text_repair import (
    hyphen_vocabulary,
    join_lines,
    line_width,
    repair_characters,
)

HEADING = "heading"
PARAGRAPH = "paragraph"
ITEM = "list"
TABLE = "table"
MESSAGE = "message"
CODE = "code"

_ATX = re.compile(r"^(#{1,6})\s+(.+?)(?:\s+#+)?$")
_SETEXT = re.compile(r"^(=+|-{3,})$")
_FENCE = re.compile(r"^(`{3,}|~{3,})")
_NUMBER = re.compile(r"^(\d{1,3}(?:\.\d{1,3}){0,4})[.)]?\s+(?=[^\W\d_])")
# A list item needs a mark after the number ("2. ", "3) ", "4.1 "): "88 hours" is text.
_NUMBERED_ITEM = re.compile(
    r"^(\d{1,3}(?=[.)]\s)|\d{1,3}(?:\.\d{1,3}){1,4}(?=[.)]?\s))[.)]?\s+(?=\S)"
)
# "§ 5", "Article 7", "المادة 3", "ماده ۴" at the start of a short line.
_NAMED_PART = re.compile(
    r"^(?:§+\s*\d|(?:chapter|section|article|appendix|annex|part|kapitel|abschnitt|artikel|anlage"
    r"|teil|capítulo|sección|artículo|anexo|parte|chapitre|annexe|partie|الفصل|المادة|القسم|الباب"
    r"|ماده|فصل|بخش|پیوست)\s+[\w۰-۹٠-٩])",
    re.IGNORECASE,
)
_BULLET = re.compile(r"^(?:[-*+•‣◦▪●–]\s+|(?:[a-zA-Z]|[ivxIVX]{1,4})[.)]\s+(?=\S))")
_BULLETS = "•‣◦▪●"
_MESSAGE = re.compile(
    r"^\[?(?:\d{4}-\d{2}-\d{2}[ T,]+\d{1,2}:\d{2}|\d{1,2}[./]\d{1,2}[./]\d{2,4},?\s+\d{1,2}:\d{2}"
    r"|\d{1,2}:\d{2}(?::\d{2})?(?:\s?[AaPp][Mm])?\]?\s+[^\W\d_][^:]{0,40}:)"
)
_TABLE_ROW = re.compile(r"^\|.*\|$|^[^|]*\S\s*\|\s*\S.*$")
_TABLE_RULE = re.compile(r"^\|?(?:\s*:?-{2,}:?\s*\|?)+$")
_PAGE_NUMBER = re.compile(
    r"(?:^|\s)(?P<of>\d{1,4})\s*(?:/|of|von|de|sur|من|از)\s*\d{1,4}$"
    r"|^(?:page|seite|página|صفحة|صفحه)\s+(?P<named>\d{1,4})$|^[-–\s]*(?P<bare>\d{1,4})[-–\s]*$",
    re.IGNORECASE,
)
_DIGITS = re.compile(r"\d+")
_MAX_HEADING_CHARS = 90
_MAX_HEADING_WORDS = 12
_UNNUMBERED_LEVEL = 2
_NESTED_LEVEL = 6
_REPEATED_LINES_MIN_PAGES = 3
_REPEATED_LINES_SHARE = 0.6
_EDGE_LINES = 2
_PICTURE = "[Image on page "
# A shorter last line of a page (a slide, a form) says nothing about the page width.
_MIN_FULL_LINE = 40


@dataclass
class StructBlock:
    kind: str
    text: str
    span: Span
    # Heading depth, 1 is the document title.
    level: int = 0
    # Header and rule lines at the top of a table block.
    header_rows: int = 0
    # Continues the last paragraph of the page before.
    continued: bool = False


@dataclass(frozen=True)
class _Line:
    text: str
    start: int
    end: int


def _lines(text: str) -> list[_Line]:
    found = []
    position = 0
    for raw in text.split("\n"):
        stripped = raw.strip()
        start = position + (len(raw) - len(raw.lstrip()) if stripped else 0)
        found.append(_Line(stripped, start, start + len(stripped)))
        position += len(raw) + 1
    return found


@dataclass(frozen=True)
class _Edges:
    """Running lines of a document: the same first or last line on most pages; in a last line
    the page's own number may differ. Other numbers count, so "Total 250" stays. A header
    stays on its first page, a footer never belongs to the text."""

    headers: frozenset[str] = frozenset()
    footers: frozenset[str] = frozenset()
    # The printed number of a page minus its place in the file (a cover without a number),
    # and whether the number stands at the top.
    shift: int = 0
    number_on_top: bool = False

    @classmethod
    def of(cls, pages: Sequence[PageLike]) -> _Edges:
        if len(pages) < _REPEATED_LINES_MIN_PAGES:
            return cls()
        texts = {
            page.page_number: [line.strip() for line in page.text.split("\n") if line.strip()]
            for page in pages
        }
        shift, on_top = _printed_numbers(texts)
        headers: set[str] = set()
        footers: set[str] = set()
        # Books print one header on left pages and another one on right pages.
        for sides in ((0, 1), (0,), (1,)):
            above: Counter[str] = Counter()
            below: Counter[str] = Counter()
            sheets = {number: lines for number, lines in texts.items() if number % 2 in sides}
            for number, lines in sheets.items():
                above.update({_edge_key(line, None) for line in lines[:_EDGE_LINES]})
                last = [lines[index] for index in _last_lines(lines)]
                below.update({_edge_key(line, number + shift) for line in last})
            needed = max(_REPEATED_LINES_MIN_PAGES, _REPEATED_LINES_SHARE * len(sheets))
            headers |= {key for key, count in above.items() if key and count >= needed}
            footers |= {key for key, count in below.items() if key and count >= needed}
        return cls(frozenset(headers), frozenset(footers), shift, on_top)


def _last_lines(lines: Sequence[str]) -> list[int]:
    """Places of the last text lines; the notes about pictures after them count as well."""
    text = [index for index, line in enumerate(lines) if not line.startswith(_PICTURE)]
    last = text[-_EDGE_LINES:]
    return [*last, *range(last[-1] + 1 if last else 0, len(lines))]


def _printed_numbers(texts: dict[int, list[str]]) -> tuple[int, bool]:
    """How far the printed page numbers are from the places in the file, when most pages
    agree, and whether they stand in the first line."""
    seen: Counter[tuple[int, bool]] = Counter()
    for number, lines in texts.items():
        text = [line for line in lines if not line.startswith(_PICTURE)]
        for line, on_top in ((text[0], True), (text[-1], False)) if len(text) > 1 else ():
            printed = _printed_number(line)
            if printed is not None:
                seen[(printed - number, on_top)] += 1
    if not seen:
        return 0, False
    found, count = seen.most_common(1)[0]
    enough = count >= max(_REPEATED_LINES_MIN_PAGES, _REPEATED_LINES_SHARE * len(texts))
    return found if enough else (0, False)


def _edge_key(line: str, page_number: int | None) -> str:
    if line.startswith(("|", "```")):
        return ""
    return _DIGITS.sub(lambda m: "#" if int(m.group()) == page_number else m.group(), line)


def _printed_number(line: str) -> int | None:
    """ "7", "- 7 -", "Page 7", "Seite 7 von 12", "Handbook - 7 / 12"."""
    found = _PAGE_NUMBER.search(line)
    if found is None or len(line) > _MAX_HEADING_CHARS:
        return None
    return int(found.group("of") or found.group("named") or found.group("bare"))


class StructureParser:
    def __init__(self, pages: Sequence[PageLike], *, paged: bool) -> None:
        self._pages = sorted(pages, key=lambda page: page.page_number)
        self._paged = paged
        self._edges = _Edges.of(self._pages) if paged else _Edges()
        self._ended_full = False
        self._shown: set[str] = set()
        self._hyphenated = hyphen_vocabulary(page.text for page in self._pages)
        self._blocks: list[StructBlock] = []
        self._numbered = False

    def parse(self) -> list[StructBlock]:
        following = [*(page.text.strip().split("\n")[0] for page in self._pages[1:]), ""]
        for page, next_text in zip(self._pages, following, strict=True):
            first = len(self._blocks)
            # The next paragraph of a document without real pages (DOCX); a page break ends it.
            self._next_text = "" if self._paged else next_text
            self._parse_page(page)
            if self._paged and 0 < first < len(self._blocks):
                self._mark_continuation(self._blocks[first - 1], self._blocks[first])
            self._ended_full = self._last_line_full
        self._settle_title()
        return self._blocks

    def _settle_title(self) -> None:
        """The first heading is the document title only when another heading follows it; a
        slide or a chapter title directly over its text is a normal section."""
        first, second = [*self._blocks, None, None][:2]
        if first and second and first.kind == HEADING and second.kind != HEADING:
            first.level = max(first.level, _UNNUMBERED_LEVEL)

    def _mark_continuation(self, before: StructBlock, after: StructBlock) -> None:
        open_end = self._ended_full or before.text[-1:] not in ".!?:;\u061f\u06d4\u2026"
        after.continued = (
            before.kind in (PARAGRAPH, ITEM, MESSAGE) and after.kind == PARAGRAPH and open_end
        ) or before.kind == after.kind == TABLE

    def _parse_page(self, page: PageLike) -> None:
        lines = _lines(page.text)
        self._page = page.page_number
        self._width = line_width(page.text)
        if self._paged:
            self._drop_edges(lines, page.page_number)
        self._open: list[_Line] = []
        self._kind = PARAGRAPH
        self._last_line_full = False
        level = getattr(page, "heading_level", None)
        if level:
            # The file says so; the rules for lines are for text without styles.
            self._numbered = True
            self._add(HEADING, repair_characters(page.text), 0, len(page.text), level=level)
            return
        index = 0
        while index < len(lines):
            index = self._take(lines, index)
        self._flush()
        # A page whose last line fills the width was cut inside a paragraph.
        last = next((line.text for line in reversed(lines) if line.text), "")
        self._last_line_full = len(last) >= max(_MIN_FULL_LINE, self._width * 0.8)

    def _drop_edges(self, lines: list[_Line], page_number: int) -> None:
        """Empty running headers (after their first appearance), footers, and page numbers."""
        filled = [index for index, line in enumerate(lines) if line.text]
        printed = page_number + self._edges.shift

        def empty(index: int) -> None:
            lines[index] = _Line("", lines[index].start, lines[index].start)

        last = [filled[place] for place in _last_lines([lines[index].text for index in filled])]
        if self._edges.number_on_top and filled:
            if _printed_number(lines[filled[0]].text) == printed:
                empty(filled[0])
        headers = set()
        for index in filled[:_EDGE_LINES]:
            key = _edge_key(lines[index].text, None)
            if key in self._edges.headers:
                headers.add(index)
                if key in self._shown:
                    empty(index)
                self._shown.add(key)
        bottom = next((i for i in reversed(last) if not lines[i].text.startswith(_PICTURE)), None)
        for index in last:
            text = lines[index].text
            number = index == bottom and _printed_number(text) == printed
            # On a page of two lines the header is one of the last lines as well.
            repeated = index not in headers and _edge_key(text, printed) in self._edges.footers
            if text and (number or repeated):
                empty(index)

    def _take(self, lines: list[_Line], index: int) -> int:
        line = lines[index]
        text = line.text
        if self._kind == CODE and self._open:
            self._open.append(line)
            if _FENCE.match(text):
                self._flush()
            return index + 1
        if not text:
            self._flush()
            return index + 1
        if _FENCE.match(text):
            self._start(CODE, line)
            return index + 1
        if _TABLE_ROW.match(text) or (self._kind == TABLE and _TABLE_RULE.match(text)):
            if self._kind != TABLE or not self._open:
                self._start(TABLE, line)
            else:
                self._open.append(line)
            return index + 1
        if self._kind == TABLE:
            self._flush()
        level, used = self._heading(lines, index)
        if level:
            self._flush()
            title = _ATX.match(text)
            heading = repair_characters(title.group(2) if title else text)
            self._add(HEADING, heading, line.start, line.end, level=level)
            return index + used
        if _MESSAGE.match(text):
            self._start(MESSAGE, line)
        elif self._starts_item(text):
            self._start(ITEM, line)
        elif any(char.isalnum() for char in text) or len(text) > 3:
            # A line without a letter or digit ("~", "' .") is a scanning mark.
            self._open.append(line)
        return index + 1

    def _starts_item(self, text: str) -> bool:
        if not (_BULLET.match(text) or _NUMBERED_ITEM.match(text)):
            return False
        if not self._open or not self._is_wrapped(self._open[-1].text) or text[0] in _BULLETS:
            return True
        # "... expire on" / "31. March ...": a wrapped line can start with a number or dash;
        # after a full line it is an item only when it goes on with the open list.
        return self._kind == ITEM and _follows(self._open[0].text, text)

    def _start(self, kind: str, line: _Line) -> None:
        self._flush()
        self._kind = kind
        self._open.append(line)

    def _flush(self) -> None:
        lines, kind = self._open, self._kind
        self._open, self._kind = [], PARAGRAPH
        if not lines:
            return
        if kind in (TABLE, CODE):
            text = "\n".join(repair_characters(line.text) for line in lines)
        else:
            parts = [line.text for line in lines]
            text = join_lines(parts, width=self._width, hyphenated=self._hyphenated)
        ruled = kind == TABLE and len(lines) > 1 and _TABLE_RULE.match(lines[1].text)
        header_rows = 0 if kind != TABLE or len(lines) < 2 else 2 if ruled else 1
        self._add(kind, text, lines[0].start, lines[-1].end, header_rows=header_rows)

    def _add(
        self, kind: str, text: str, start: int, end: int, *, level: int = 0, header_rows: int = 0
    ) -> None:
        if text:
            span = Span(self._page, start, end)
            self._blocks.append(StructBlock(kind, text, span, level, header_rows))

    def _heading(self, lines: list[_Line], index: int) -> tuple[int, int]:
        """(level, lines used) when the line is a heading, else (0, 0)."""
        text = lines[index].text
        title = _ATX.match(text)
        if title:
            return len(title.group(1)), 1
        after = lines[index + 1].text if index + 1 < len(lines) else ""
        short = len(text) <= _MAX_HEADING_CHARS and len(text.split()) <= _MAX_HEADING_WORDS
        if short and _SETEXT.match(after):
            return (1 if after[0] == "=" else 2), 2
        if not short or text[-1] in ".!?:;,\u061f\u06d4\u060c-":
            return 0, 0
        following = next((line.text for line in lines[index + 1 :] if line.text), self._next_text)
        number = _NUMBER.match(text)
        if number:
            return self._numbered_heading(number.group(1), text, following), 1
        if _BULLET.match(text) or _MESSAGE.match(text) or after[:1].islower():
            return 0, 0
        if _NAMED_PART.match(text):
            self._numbered = True
            return _UNNUMBERED_LEVEL, 1
        if self._stands_alone(lines, index) or (text.isupper() and len(text) > 3):
            return self._unnumbered_level(), 1
        return 0, 0

    def _numbered_heading(self, number: str, text: str, following: str) -> int:
        """The level of a numbered short line, 0 when it is a list item or wrapped text."""
        depth = _depth(number)
        body = _NUMBER.sub("", text)
        if not following or body[0].islower():
            return 0
        if _item_depth(following) == depth or self._previous_item_depth() == depth:
            return 0
        if self._open and self._kind == PARAGRAPH and self._is_wrapped(self._open[-1].text):
            return 0
        self._numbered = True
        return depth + 1

    def _is_wrapped(self, text: str) -> bool:
        """The line fills the page width and its sentence goes on in the next line."""
        return len(text) >= self._width * 0.8 and text[-1] not in ".!?:\u061f\u06d4"

    def _previous_item_depth(self) -> int:
        """Numbering depth of the short list item directly before, 0 without one."""
        if self._open:
            text = self._open[0].text if self._kind == ITEM and len(self._open) == 1 else ""
        else:
            last = self._blocks[-1] if self._blocks else None
            text = last.text if last is not None and last.kind == ITEM else ""
        return _item_depth(text) if len(text) <= _MAX_HEADING_CHARS else 0

    def _unnumbered_level(self) -> int:
        if not self._blocks:
            return 1
        return _NESTED_LEVEL if self._numbered else _UNNUMBERED_LEVEL

    def _stands_alone(self, lines: list[_Line], index: int) -> bool:
        """A short title between blank lines (or alone in a DOCX paragraph), followed by a
        longer text, a list, or a numbered heading."""
        text = lines[index].text
        letters = sum(char.isalpha() or char.isspace() for char in text)
        if text[0].islower() or letters < len(text) * 0.7 or self._open:
            return False
        if index and lines[index - 1].text:
            return False
        if index + 1 < len(lines):
            if lines[index + 1].text:
                return False
            following = next((line.text for line in lines[index + 1 :] if line.text), "")
        else:
            following = self._next_text
        return len(following) > len(text) or bool(
            _BULLET.match(following) or _NUMBERED_ITEM.match(following)
        )


def _depth(number: str) -> int:
    return number.count(".") + 1


def _follows(before: str, text: str) -> bool:
    """The next item of a list: the same bullet, or the next number or letter."""
    marks = [item.split()[0].strip(".)") for item in (before, text)]
    first, second = (mark.rpartition(".") for mark in marks)
    if first[0] != second[0]:
        return False
    if first[2].isdigit() and second[2].isdigit():
        return int(second[2]) == int(first[2]) + 1
    if first[2].isalpha() and second[2].isalpha() and len(first[2]) == len(second[2]) == 1:
        return ord(second[2]) == ord(first[2]) + 1
    return first[2] == second[2]


def _item_depth(text: str) -> int:
    number = _NUMBERED_ITEM.match(text)
    return _depth(number.group(1)) if number else 0
