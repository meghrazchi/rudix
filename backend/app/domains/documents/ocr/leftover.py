"""Second look at ink the first recognition left out.

Tesseract's layout analysis drops short last lines of right-to-left paragraphs, single digits
in table columns, and axis titles printed upwards. The unread pieces are cut out, put below
each other on one new image, and recognized in a single extra run.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from statistics import median

import numpy as np

from app.domains.documents.ocr.layout import mean_confidence, union
from app.domains.documents.ocr.page_image import Box, Gray, ink, long_runs
from app.domains.documents.ocr.tesseract_cli import RAW_LINE, SINGLE_BLOCK, Word

LEFTOVER = -1
_MAX_PIECES = 120
_MIN_CONFIDENCE = 0.6
_WHITE = 255
_MAX_RAW_LINES = 8
_RAW_PAD = 10
_SOLID_POINTS = 24


@dataclass(frozen=True)
class Piece:
    box: tuple[int, int, int, int]  # x0, y0, x1, y1 in image pixels
    upright: bool


def _runs(used: np.ndarray, gap: int) -> list[tuple[int, int]]:
    """Ranges of used positions, joined over gaps smaller than ``gap``."""
    positions = np.flatnonzero(used)
    if not len(positions):
        return []
    breaks = np.flatnonzero(np.diff(positions) > gap)
    starts = np.concatenate(([0], breaks + 1))
    ends = np.concatenate((breaks, [len(positions) - 1]))
    return [(int(positions[a]), int(positions[b]) + 1) for a, b in zip(starts, ends, strict=True)]


def _split(mask: np.ndarray, x0: int, y0: int, height: float, depth: int = 0) -> list[Box]:
    """Cut an area at blank rows, then at wide blank columns, until nothing divides it."""
    rows = _runs(mask.any(axis=1), max(1, round(0.12 * height)))
    boxes: list[Box] = []
    for top, bottom in rows:
        band = mask[top:bottom]
        columns = _runs(band.any(axis=0), round(1.5 * height))
        for left, right in columns:
            whole = len(rows) == 1 and len(columns) == 1
            if whole or depth >= 6:
                boxes.append((x0 + left, y0 + top, x0 + right, y0 + bottom))
            else:
                area = band[:, left:right]
                boxes.extend(_split(area, x0 + left, y0 + top, height, depth + 1))
    return boxes


def _join_upwards(boxes: Sequence[Box], height: float) -> list[Box]:
    """Letters printed upwards come out one by one; put them together again."""
    joined: list[Box] = []
    for box in sorted(boxes, key=lambda b: b[1]):
        for index, other in enumerate(joined):
            overlap = min(box[2], other[2]) - max(box[0], other[0])
            narrow = max(box[2], other[2]) - min(box[0], other[0]) <= 2 * height
            if narrow and overlap > 0 and box[1] - other[3] <= 0.6 * height:
                joined[index] = union([box, other])
                break
        else:
            joined.append(box)
    return joined


def unread_pieces(pixels: Gray, words: Sequence[Word], *, dpi: float) -> list[Piece]:
    """Text-sized ink outside the recognized words."""
    mask = ink(pixels)
    # Axes, frames, grid lines, and chart bars connect the labels around them.
    solid = max(20, round(dpi / 72 * _SOLID_POINTS))
    mask &= ~(long_runs(mask, solid) | long_runs(mask.T, solid).T)
    height = median(w.box[3] - w.box[1] for w in words) if words else dpi / 72 * 9
    pad = max(2, round(0.25 * height))
    for word in words:
        x0, y0, x1, y1 = (round(value) for value in word.box)
        mask[max(0, y0 - pad) : y1 + pad, max(0, x0 - pad) : x1 + pad] = False
    pieces: list[Piece] = []
    for left, top, right, bottom in _join_upwards(_split(mask, 0, 0, height), height):
        wide, high = right - left, bottom - top
        filled = mask[int(top) : int(bottom), int(left) : int(right)].mean()
        box = (int(left), int(top), int(right), int(bottom))
        if filled > 0.75 or min(wide, high) < 0.1 * height:
            continue
        if 0.45 * height <= high <= 2.5 * height and wide >= 0.12 * height:
            pieces.append(Piece(box, upright=True))
        elif 0.45 * height <= wide <= 2.5 * height and high > 3 * height:
            pieces.append(Piece(box, upright=False))
    return pieces[:_MAX_PIECES]


def read_pieces(
    pixels: Gray, pieces: Sequence[Piece], *, dpi: float, read: Callable[[Gray, int], list[Word]]
) -> list[list[Word]]:
    """The words of each piece (one list per piece that has any), in image positions.

    ``read`` recognizes an image in a page segmentation mode.
    """
    cuts = [_cut(pixels, piece) for piece in pieces]
    margin = round(dpi / 5)
    line = max(cut.shape[0] for cut in cuts) + margin // 2
    sheet = np.full(
        (2 * margin + line * len(cuts), 2 * margin + max(cut.shape[1] for cut in cuts)),
        _WHITE,
        dtype=np.uint8,
    )
    bottoms = [margin + line * (index + 1) - margin // 4 for index in range(len(cuts))]
    for cut, bottom in zip(cuts, bottoms, strict=True):
        # On a common base line: rows of equal distance are found reliably.
        sheet[bottom - cut.shape[0] : bottom, margin : margin + cut.shape[1]] = cut
    found: list[list[Word]] = [[] for _ in pieces]
    for word in read(sheet, SINGLE_BLOCK):
        index = int(((word.box[1] + word.box[3]) / 2 - margin) // line)
        if 0 <= index < len(pieces) and word.confidence >= _MIN_CONFIDENCE:
            origin = (margin, bottoms[index] - cuts[index].shape[0])
            found[index].append(_placed(word, pieces[index], origin, index))
    # Tesseract's line finder ignores some lines altogether; its raw line mode has none.
    lines = [i for i, cut in enumerate(cuts) if not found[i] and cut.shape[1] > 3 * cut.shape[0]]
    for index in sorted(lines, key=lambda i: -cuts[i].shape[1])[:_MAX_RAW_LINES]:
        padded = np.pad(cuts[index], _RAW_PAD, constant_values=_WHITE)
        words = read(padded, RAW_LINE)
        if mean_confidence(words) >= _MIN_CONFIDENCE:
            origin = (_RAW_PAD, _RAW_PAD)
            found[index] = [_placed(word, pieces[index], origin, index) for word in words]
    return [words for words in found if words]


def _cut(pixels: Gray, piece: Piece) -> Gray:
    x0, y0, x1, y1 = piece.box
    cut = pixels[max(0, y0 - 2) : y1 + 2, max(0, x0 - 2) : x1 + 2]
    return cut if piece.upright else np.rot90(cut, -1)


def _placed(word: Word, piece: Piece, origin: tuple[int, int], index: int) -> Word:
    x0, y0, x1, y1 = word.box
    left, top = max(0, piece.box[0] - 2), max(0, piece.box[1] - 2)
    if piece.upright:
        dx, dy = left - origin[0], top - origin[1]
        box: Box = (x0 + dx, y0 + dy, x1 + dx, y1 + dy)
    else:
        # Undo the clockwise turn: along the sheet is upwards on the page.
        bottom = piece.box[3] + 2
        box = (
            left + (y0 - origin[1]), bottom - (x1 - origin[0]),
            left + (y1 - origin[1]), bottom - (x0 - origin[0]),
        )  # fmt: skip
    return Word(word.text, box, word.confidence, line=(LEFTOVER, index))
