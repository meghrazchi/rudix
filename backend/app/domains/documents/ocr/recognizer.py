"""One page (or one picture on a page) to text, tables, boxes, and an honest confidence.

Order: find the rotation, render at the resolution the scan has, clean the image, take the
ruling lines out, recognize, and look again only where the first result gives a reason to:
low confidence (page upside down, other script), another language, ink nobody read.
"""

from __future__ import annotations

import hashlib
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from app.domains.documents.ocr import tesseract_cli as tesseract
from app.domains.documents.ocr.charts import chart_heading, find_chart
from app.domains.documents.ocr.languages import for_script, guess_language, usable
from app.domains.documents.ocr.layout import (
    Line,
    engine_lines,
    make_line,
    mean_confidence,
    overlaps,
    paragraphs,
    printed_upwards,
    reading_order,
)
from app.domains.documents.ocr.leftover import read_pieces, unread_pieces
from app.domains.documents.ocr.page_image import (
    Box,
    Gray,
    PageImage,
    Rulings,
    find_rotation,
    ink,
    render_clean,
    take_rulings,
)
from app.domains.documents.ocr.tables import (
    TableGrid,
    aligned_tables,
    flatten_header,
    inside,
    ruled_boxes,
    ruled_table,
)
from app.domains.documents.ocr.tesseract_cli import Word

MIN_DPI = 200
_GOOD_CONFIDENCE = 0.75
_NOISE_CONFIDENCE = 0.35
_DOUBTFUL = 0.6
_NOISE_EFFECT = 0.05  # share of weak words
_MIN_INK_PIXELS = 60
_REMEMBERED = 32
AREA = -2


@dataclass(frozen=True)
class Block:
    """A line or a table row with its place on the displayed page (fractions 0 to 1)."""

    text: str
    box: Box
    confidence: float


@dataclass(frozen=True)
class RecognizedTable:
    box: Box
    rows: list[list[str]]
    row_boxes: list[Box]
    confidence: float


@dataclass
class Recognized:
    parts: list[list[Block]] = field(default_factory=list)  # paragraphs and tables
    tables: list[RecognizedTable] = field(default_factory=list)
    confidence: float = 0.0
    languages: list[str] = field(default_factory=list)
    chart: bool = False
    blank: bool = False  # nothing printed, as opposed to ink that was not readable

    @property
    def text(self) -> str:
        return "\n\n".join("\n".join(block.text for block in part) for part in self.parts)


@dataclass
class _Reading:
    image: PageImage
    rulings: Rulings
    words: list[Word]
    confidence: float
    languages: list[str]


def table_blocks(rows: list[list[str]], boxes: list[Box], confidence: float) -> list[Block]:
    """Markdown rows; the separator line belongs to the header row's block."""
    blocks = []
    for index, (row, box) in enumerate(zip(rows, boxes, strict=True)):
        text = "| " + " | ".join(row) + " |"
        if index == 0:
            text += "\n| " + " | ".join("---" for _ in row) + " |"
        blocks.append(Block(text, box, confidence))
    return blocks


def _replace(
    words: list[Word], doubtful: list[Word], groups: list[list[Word]]
) -> tuple[list[Word], list[Line]]:
    """Put surer readings in the place of doubtful words; the rest become new lines."""
    lines: list[Line] = []
    for group in groups:
        # A word that an earlier group already replaced is no longer in the list.
        old = [w for w in doubtful if w in words and any(overlaps(w.box, n.box) for n in group)]
        lines_hit = {word.line for word in old}
        if len(lines_hit) != 1:
            words = [word for word in words if word not in old]
            lines.append(make_line(group))
            continue
        place = words.index(old[0])
        line = lines_hit.pop()
        moved = [Word(new.text, new.box, new.confidence, line) for new in group]
        rest = [word for word in words[place:] if word not in old]
        words = words[:place] + moved + rest
    return words, lines


def _is_doubtful(reading: _Reading) -> bool:
    """Low mean confidence, or many weak words beside a few sure numbers."""
    return reading.confidence < _GOOD_CONFIDENCE or _weak_share(reading) > 0.25


def _weak_share(reading: _Reading) -> float:
    weak = sum(word.confidence < _DOUBTFUL for word in reading.words)
    return weak / max(1, len(reading.words))


def _is_speck(word: Word) -> bool:
    """A bullet, legend mark, or speck read as a letter; doubtful digits are kept."""
    if not any(char.isalnum() for char in word.text):
        return word.confidence < _DOUBTFUL
    return word.confidence < 0.5 and len(word.text) <= 2 and not word.text.isdigit()


def _is_as_good(again: TableGrid, first: TableGrid) -> bool:
    filled = [sum(bool(cell) for row in grid.rows for cell in row) for grid in (again, first)]
    return (
        len(again.rows) == len(first.rows)
        and filled[0] >= filled[1]
        and again.confidence >= first.confidence - 0.03
    )


def _is_noise(line: Line) -> bool:
    if not any(char.isalnum() for char in line.text):
        return True
    limit = _NOISE_CONFIDENCE if len(line.text) > 3 else _DOUBTFUL
    return line.confidence < limit


def _mostly_sideways(words: list[Word]) -> bool:
    """Whether the longer words stand on end: Tesseract reads them, but in the wrong order."""
    long_words = [word.box for word in words if len(word.text) >= 4]
    standing = sum(y1 - y0 > x1 - x0 for x0, y0, x1, y1 in long_words)
    return 2 * standing > len(long_words)


class PageRecognizer:
    """Reads pages of one document; remembers the language that worked for the last page."""

    def __init__(
        self,
        languages: list[str],
        *,
        max_dpi: int,
        fixed_languages: bool = False,
        timeout: float | None = None,
        folder: str | None = None,
    ) -> None:
        self._installed = tesseract.installed_languages()
        self._languages = usable(languages, self._installed) or languages
        self._fixed = fixed_languages
        self._max_dpi = max(MIN_DPI, max_dpi)
        self._timeout = timeout
        self._folder = folder
        self._known: OrderedDict[str, Recognized] = OrderedDict()

    def read(self, page: Any, *, region: Box | None = None, hide: list[Box] | None = None,
             scan_dpi: float | None = None, picture: bool = False) -> Recognized:  # fmt: skip
        """``region`` and ``hide`` (already readable text) are boxes in page points.

        A ``picture`` without clear text (a photo) is given up after the first look.
        """
        dpi = min(self._max_dpi, max(MIN_DPI, scan_dpi or MIN_DPI))
        rotation = find_rotation(page, region=region)
        image, rulings = self._prepare(page, dpi, rotation, region, hide)
        if int(ink(image.pixels).sum()) < _MIN_INK_PIXELS:
            return Recognized(languages=self._languages, blank=True)
        # A photo or logo without text that comes back on many pages is looked at once.
        key = hashlib.sha256(image.pixels.tobytes() + repr(image.pixels.shape).encode()).hexdigest()
        known = self._known.get(key)
        if known is not None and not known.parts:
            return known
        reading = self._recognize(image, rulings, self._languages)
        if _mostly_sideways(reading.words):
            # Many alike lines (a form, a price list) form columns that look like text lines.
            other_way = 0.0 if abs(rotation) > 45 else 90.0
            image, rulings = self._prepare(page, dpi, other_way, region, hide)
            reading = self._recognize(image, rulings, self._languages)
        if picture and reading.confidence < _DOUBTFUL and not _fills(page, region):
            self._remember(key, Recognized(languages=reading.languages))
            return self._known[key]
        if reading.image.noisy and _weak_share(reading) > _NOISE_EFFECT:
            reading = self._smoother(page, region, hide, reading)
        if _is_doubtful(reading):
            reading = self._turned(page, region, hide, reading)
        if (
            not reading.image.noisy
            and reading.confidence < _GOOD_CONFIDENCE
            and dpi < self._max_dpi
        ):
            reading = self._finer(page, region, hide, reading)
        reading = self._in_its_language(reading)
        result = self._compose(reading, page.number + 1)
        self._remember(key, result)
        return result

    def _remember(self, key: str, result: Recognized) -> None:
        self._known[key] = result
        if len(self._known) > _REMEMBERED:
            self._known.popitem(last=False)

    def _prepare(
        self, page: Any, dpi: float, rotation: float, region: Box | None, hide: list[Box] | None
    ) -> tuple[PageImage, Rulings]:
        image = render_clean(page, dpi=dpi, rotation=rotation, region=region, hide=hide or ())
        return image, take_rulings(image)

    def _run(self, pixels: Gray, languages: list[str], dpi: float, mode: int) -> list[Word]:
        return tesseract.recognize(
            pixels,
            languages=languages,
            dpi=dpi,
            mode=mode,
            timeout=self._timeout,
            folder=self._folder,
        )

    def _recognize(self, image: PageImage, rulings: Rulings, languages: list[str]) -> _Reading:
        """Cells of ruled tables are read apart from the running text: Tesseract's layout
        analysis would drop short cells or join them with the text beside the table."""
        areas = ruled_boxes(rulings)
        pixels = image.pixels
        words: list[Word] = []
        if areas:
            pixels = pixels.copy()
            for index, (x0, y0, x1, y1) in enumerate(areas):
                left, top = max(0, int(x0) - 4), max(0, int(y0) - 4)
                pixels[top : int(y1) + 5, left : int(x1) + 5] = 255
                words += self._read_area(image, areas[index], languages, index)
        if not areas or int(ink(pixels).sum()) >= _MIN_INK_PIXELS:
            words += self._run(pixels, languages, image.dpi, tesseract.AUTO)
        return _Reading(image, rulings, words, mean_confidence(words), languages)

    def _read_area(
        self, image: PageImage, area: Box, languages: list[str], index: int
    ) -> list[Word]:
        """The words of a table as one block, so that short cells are kept."""
        left, top = max(0, int(area[0]) - 4), max(0, int(area[1]) - 4)
        cut = image.pixels[top : int(area[3]) + 5, left : int(area[2]) + 5]
        return [
            Word(
                word.text,
                (word.box[0] + left, word.box[1] + top, word.box[2] + left, word.box[3] + top),
                word.confidence,
                (AREA, index, *word.line),
            )
            for word in self._run(cut, languages, image.dpi, tesseract.SINGLE_BLOCK)
        ]

    def _turned(
        self, page: Any, region: Box | None, hide: list[Box] | None, reading: _Reading
    ) -> _Reading:
        """Upside down or another script: try what Tesseract's orientation detection says,
        or the half turn when it cannot tell, and keep the more confident reading."""
        image = reading.image
        seen = tesseract.detect_orientation(
            image.pixels, dpi=image.dpi, timeout=self._timeout, folder=self._folder
        )
        arabic = [] if self._fixed else for_script("Arabic", self._installed)
        if seen is not None:
            script = [] if self._fixed else for_script(seen.script, self._installed)
            choices = [(seen.rotate, script or reading.languages)]
        else:  # too few characters to tell: try both
            choices = [(180, reading.languages), (0, arabic or reading.languages)]
        best = reading
        for turn, languages in choices:
            if turn == 0 and languages == reading.languages:
                continue
            rulings = reading.rulings
            if turn:
                rotation = reading.image.rotation + turn
                image, rulings = self._prepare(page, image.dpi, rotation, region, hide)
            else:
                image = reading.image
            other = self._recognize(image, rulings, languages)
            best = max(best, other, key=lambda item: item.confidence)
        return best

    def _smoother(
        self, page: Any, region: Box | None, hide: list[Box] | None, reading: _Reading
    ) -> _Reading:
        """Noise that survived the first cleaning: once more, smoothed harder."""
        old = reading.image
        image = render_clean(
            page, dpi=old.dpi, rotation=old.rotation, region=region,
            hide=hide or (), smoother=True,
        )  # fmt: skip
        other = self._recognize(image, take_rulings(image), reading.languages)
        return other if other.confidence > reading.confidence else reading

    def _finer(
        self, page: Any, region: Box | None, hide: list[Box] | None, reading: _Reading
    ) -> _Reading:
        """Very small or faint print: once more at the highest resolution."""
        rotation = reading.image.rotation
        image, rulings = self._prepare(page, self._max_dpi, rotation, region, hide)
        other = self._recognize(image, rulings, reading.languages)
        return other if other.confidence > reading.confidence else reading

    def _in_its_language(self, reading: _Reading) -> _Reading:
        if self._fixed:
            return reading
        guess = guess_language(" ".join(word.text for word in reading.words))
        if guess is not None and guess in self._installed and reading.languages[0] != guess:
            other = self._recognize(reading.image, reading.rulings, [guess])
            if other.confidence >= reading.confidence - 0.03:
                reading = other
        if reading.confidence >= _GOOD_CONFIDENCE:
            self._languages = reading.languages
        return reading

    def _compose(self, reading: _Reading, page_number: int) -> Recognized:
        image = reading.image
        extra: list[Line] = []
        # Doubtful words count as unread; the second look replaces them when it is surer.
        upwards = printed_upwards(reading.words)
        doubtful = [w for w in reading.words if w.confidence < _DOUBTFUL or w in upwards]
        sure = [word for word in reading.words if word not in doubtful]
        pieces = unread_pieces(image.pixels, sure, dpi=image.dpi)
        words = list(reading.words)
        if pieces:
            groups = read_pieces(
                image.pixels, pieces, dpi=image.dpi,
                read=lambda cut, mode: self._run(cut, reading.languages, image.dpi, mode),
            )  # fmt: skip
            words, extra = _replace(words, doubtful, groups)
        reading.words = [word for word in words if not _is_speck(word)]
        words = reading.words + [word for line in extra for word in line.words]
        grids: list[TableGrid] = []
        for area in ruled_boxes(reading.rulings):
            grid = ruled_table(area, reading.rulings, words)
            if grid is not None:
                grids.append(grid)
        rest = [w for w in words if not any(inside([w], grid.box) for grid in grids)]
        for index, grid in enumerate(aligned_tables(rest)):
            again = aligned_tables(
                self._read_area(image, grid.box, reading.languages, len(grids) + index)
            )
            grids.append(again[0] if len(again) == 1 and _is_as_good(again[0], grid) else grid)
        return self._ordered(reading, words, extra, grids, page_number)

    def _ordered(
        self, reading: _Reading, words: list[Word], extra: list[Line], grids: list[TableGrid],
        page_number: int,
    ) -> Recognized:  # fmt: skip
        fraction = reading.image.fraction
        lines = [
            line
            for line in [*engine_lines(reading.words), *extra]
            if not any(inside([Word("", line.box, 0.0)], grid.box) for grid in grids)
            and not _is_noise(line)
        ]
        spoken = [word for line in lines for word in line.words]
        spoken += [word for grid in grids for word in inside(words, grid.box)]
        result = Recognized(
            languages=reading.languages, confidence=round(mean_confidence(spoken), 3)
        )
        # Tables and the chart take part in the reading order as one box each.
        parts: dict[int, list[Block]] = {}
        units: list[Line] = []
        for grid in grids:
            table = _finished_table(grid, fraction)
            result.tables.append(table)
            units.append(Line("", grid.box, grid.confidence))
            parts[id(units[-1])] = table_blocks(table.rows, table.row_boxes, table.confidence)
        chart = find_chart(lines)
        if chart is not None:
            result.chart = True
            members = reading_order([lines[index] for index in chart.lines])
            lines = [line for index, line in enumerate(lines) if index not in chart.lines]
            units.append(Line("", chart.box, 1.0))
            parts[id(units[-1])] = [
                Block(chart_heading(page_number), fraction(chart.box), 1.0),
                *(Block(line.text, fraction(line.box), line.confidence) for line in members),
            ]
        text: list[Line] = []
        for line in [*reading_order([*lines, *units]), None]:
            part = parts.get(id(line)) if line is not None else None
            if line is not None and part is None:
                text.append(line)
                continue
            result.parts += [
                [Block(item.text, fraction(item.box), item.confidence) for item in paragraph]
                for paragraph in paragraphs(text)
            ]
            text = []
            if part is not None:
                result.parts.append(part)
        return result


def _finished_table(grid: TableGrid, fraction: Callable[[Box], Box]) -> RecognizedTable:
    rows = flatten_header(grid.rows)
    boxes = [fraction(box) for box in grid.row_boxes]
    if len(rows) < len(boxes):
        first, second = boxes[0], boxes[1]
        boxes = [(first[0], first[1], second[2], second[3]), *boxes[2:]]
    return RecognizedTable(fraction(grid.box), rows, boxes, grid.confidence)


def _fills(page: Any, region: Box | None) -> bool:
    """Whether the region is (nearly) the whole page: a scan, not a picture on a page."""
    if region is None:
        return True
    area = (region[2] - region[0]) * (region[3] - region[1])
    return bool(area > 0.6 * page.rect.width * page.rect.height)
