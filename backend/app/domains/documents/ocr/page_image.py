"""Page rendering for OCR: orientation, skew, noise, and ruling lines (numpy and PyMuPDF only).

Rotation is done by the renderer (one resampling, no image library), and ``PageImage`` keeps
the inverse mapping, so every box is reported on the page as it is displayed.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

import fitz  # type: ignore[import-untyped]
import numpy as np
from numpy.typing import NDArray

Gray = NDArray[np.uint8]
Mask = NDArray[np.bool_]
Box = tuple[float, float, float, float]

_ANALYSIS_DPI = 100
_MAX_SKEW_DEGREES = 6.0
_MIN_SKEW_DEGREES = 0.3
# A 200-inch-wide plan would need gigabytes at 300 dpi; the resolution drops instead.
MAX_PIXELS = 40_000_000
_SPECKLE_SHARE = 0.006
_TILE = 32
_BAND = 256  # rows worked on at a time, to bound the memory of large pages
_DARK_PAPER = 100
_EVEN_PAPER = 40
_EVEN_NOISE = 5.0
_VISIBLE_NOISE = 2.5
_STRONG_NOISE = 30.0
_MAX_SMOOTHING = 6
_LINE_POINTS = 36.0


@dataclass
class PageImage:
    """A grey rendering of ``region`` of a page, turned by ``rotation`` degrees."""

    pixels: Gray
    dpi: float
    rotation: float
    page_size: tuple[float, float]
    inverse: Any  # fitz.Matrix from image pixels to page points
    noisy: bool = False  # the paper had visible noise before cleaning

    def fraction(self, box: Box) -> Box:
        """An image box as fractions of the displayed page (bounding box when rotated)."""
        rect = fitz.Rect(box) * self.inverse
        rect.normalize()
        width, height = self.page_size
        x0, x1 = (min(1.0, max(0.0, x / width)) for x in (rect.x0, rect.x1))
        y0, y1 = (min(1.0, max(0.0, y / height)) for y in (rect.y0, rect.y1))
        return (round(x0, 5), round(y0, 5), round(x1, 5), round(y1, 5))

    def erase(self, box: Box) -> None:
        """Paint a box given in page points white."""
        rect = fitz.Rect(box) * ~self.inverse
        rect.normalize()
        x0, y0, x1, y1 = (max(0, round(value)) for value in rect)
        self.pixels[y0 : y1 + 1, x0 : x1 + 1] = 255


@dataclass
class Rulings:
    """Ruling lines in image pixels: (position, start, end), sorted by position."""

    horizontal: list[tuple[int, int, int]] = field(default_factory=list)
    vertical: list[tuple[int, int, int]] = field(default_factory=list)


def render(page: Any, *, dpi: float, rotation: float = 0.0, region: Box | None = None) -> PageImage:
    """Render a page, or ``region`` of it (displayed page points), in grey."""
    clip = page.rect if region is None else fitz.Rect(region) & page.rect
    zoom = dpi / 72
    size = clip.width * clip.height * zoom * zoom
    if size > MAX_PIXELS:
        zoom *= math.sqrt(MAX_PIXELS / size)
    matrix = fitz.Matrix(zoom, zoom).prerotate(rotation)
    pixmap = page.get_pixmap(matrix=matrix, colorspace=fitz.csGRAY, alpha=False, clip=clip)
    rows = np.frombuffer(pixmap.samples, np.uint8).reshape(pixmap.height, pixmap.stride)
    # Tesseract misses text that touches the border of a cut-out picture.
    pad = 0 if region is None else round(zoom * 7)
    pixels = np.pad(rows[:, : pixmap.width], pad, mode="edge")
    inverse = fitz.Matrix(1, 0, 0, 1, pixmap.x - pad, pixmap.y - pad) * ~matrix
    return PageImage(
        pixels=pixels,
        dpi=zoom * 72,
        rotation=rotation,
        page_size=(page.rect.width, page.rect.height),
        inverse=inverse,
    )


def render_clean(
    page: Any, *, dpi: float, rotation: float = 0.0, region: Box | None = None,
    hide: Sequence[Box] = (), smoother: bool = False,
) -> PageImage:  # fmt: skip
    """``render`` and ``clean``; strong noise is averaged away at half the resolution, which
    keeps the strokes that a filter at full resolution would wash out. ``smoother`` takes out
    more noise at the price of thin strokes: for a page that was not readable otherwise."""
    image = render(page, dpi=dpi, rotation=rotation, region=region)
    noise = _noise(image.pixels) if min(image.pixels.shape) >= 3 * _TILE else 0.0
    if noise > _STRONG_NOISE:
        image = render(page, dpi=image.dpi / 2, rotation=rotation, region=region)
    image.noisy = noise > _VISIBLE_NOISE
    for box in hide:
        image.erase(box)
    if smoother:  # dots of a coarse scan cover several pixels here
        image.pixels = _median(_median(image.pixels))
    image.pixels = clean(image.pixels)
    return image


def ink(pixels: Gray) -> Mask:
    """Dark pixels, by Otsu's threshold; empty for a page of one shade."""
    counts = np.bincount(pixels.ravel(), minlength=256).astype(np.float64)
    levels = np.arange(256)
    weight = np.cumsum(counts)
    mean = np.cumsum(counts * levels)
    total, total_mean = weight[-1], mean[-1]
    rest = total - weight
    valid = (weight > 0) & (rest > 0)
    between = np.zeros(256)
    between[valid] = (total_mean * weight[valid] - total * mean[valid]) ** 2 / (
        weight[valid] * rest[valid]
    )
    threshold = int(np.argmax(between))
    low = mean[threshold] / max(1.0, weight[threshold])
    high = (total_mean - mean[threshold]) / max(1.0, rest[threshold])
    if high - low < 24:
        return np.zeros(pixels.shape, dtype=np.bool_)
    return np.asarray(pixels <= threshold, dtype=np.bool_)


def _profile_score(rows: NDArray[Any], size: int) -> float:
    profile = np.bincount(rows, minlength=size).astype(np.float64)
    return float(np.square(np.diff(profile)).sum())


def _best_angle(along: NDArray[Any], across: NDArray[Any], size: int) -> tuple[float, float]:
    """Skew of the text lines and its score (sharpness of the line profile)."""

    # Room for the largest shift, so that no row is folded onto the border.
    room = math.ceil(float(along.max()) * math.tan(math.radians(_MAX_SKEW_DEGREES + 1)))

    def score(angle: float) -> float:
        shifted = (across - along * math.tan(math.radians(angle))).astype(np.int64)
        return _profile_score(shifted + room, size + 2 * room)

    coarse = np.arange(-_MAX_SKEW_DEGREES, _MAX_SKEW_DEGREES + 0.01, 0.5)
    best = max(coarse, key=score)
    fine = [best + step for step in np.arange(-0.4, 0.41, 0.1)]
    angle = float(max(fine, key=score))
    straight, turned = score(0.0), score(angle)
    return (angle, turned) if turned > 1.1 * straight else (0.0, straight)


def find_rotation(page: Any, *, region: Box | None = None) -> float:
    """Degrees that make the text lines horizontal: skew, plus 90 for a sideways page.

    Whether the result is upside down cannot be seen here; the recognizer turns the page
    when the recognition confidence is low.
    """
    image = render(page, dpi=_ANALYSIS_DPI, region=region)
    mask = ink(clean(image.pixels))
    ys, xs = np.nonzero(mask)
    if len(xs) < 200:
        return 0.0
    if len(xs) > 150_000:
        step = len(xs) // 150_000 + 1
        ys, xs = ys[::step], xs[::step]
    height, width = mask.shape
    flat, flat_score = _best_angle(xs, ys, height)
    upright, upright_score = _best_angle(ys, xs, width)
    if upright_score > 1.5 * flat_score:
        return 90.0 + (upright if abs(upright) >= _MIN_SKEW_DEGREES else 0.0)
    return -flat if abs(flat) >= _MIN_SKEW_DEGREES else 0.0


def clean(pixels: Gray) -> Gray:
    """Dark text on an even white background: shading, reversed colours, and noise removed.

    A clean page passes unchanged (each step tests first whether it is needed).
    """
    if min(pixels.shape) < 3 * _TILE:
        return pixels
    pixels = _smooth(_despeckle(pixels))
    paper = _paper(pixels)
    if float(np.median(paper)) < _DARK_PAPER:
        pixels = 255 - pixels
        paper = _paper(pixels)
    if float(np.percentile(paper, 95) - np.percentile(paper, 5)) < _EVEN_PAPER:
        return pixels
    height, width = pixels.shape
    rows = np.minimum((np.arange(height) + 0.5) / _TILE - 0.5, paper.shape[0] - 1)
    columns = np.minimum((np.arange(width) + 0.5) / _TILE - 0.5, paper.shape[1] - 1)
    top, left = np.clip(rows, 0, None), np.clip(columns, 0, None)
    y0, x0 = top.astype(int), left.astype(int)
    y1, x1 = np.minimum(y0 + 1, paper.shape[0] - 1), np.minimum(x0 + 1, paper.shape[1] - 1)
    across = (left - x0).astype(np.float32)
    result = np.empty_like(pixels)
    for row in range(height):
        down = float(top[row] - y0[row])
        line = paper[y0[row]] * (1 - down) + paper[y1[row]] * down
        light = line[x0] * (1 - across) + line[x1] * across
        result[row] = np.clip(pixels[row] * (245.0 / np.maximum(light, 16.0)), 0, 255)
    return result


def _paper(pixels: Gray) -> NDArray[np.float32]:
    """The shade of the paper per tile (the 85th percentile is not reached by text)."""
    height, width = (size // _TILE for size in pixels.shape)
    tiles = pixels[: height * _TILE, : width * _TILE].reshape(height, _TILE, width, _TILE)
    joined = tiles.transpose(0, 2, 1, 3).reshape(height, width, _TILE * _TILE)
    rank = int(_TILE * _TILE * 0.85)
    return np.partition(joined, rank, axis=2)[:, :, rank].astype(np.float32)


def _noise(pixels: Gray) -> float:
    """Spread of the shades inside small tiles of plain paper (the margins at least)."""
    height, width = (size // 16 for size in pixels.shape)
    tiles = pixels[: height * 16, : width * 16].reshape(height, 16, width, 16)
    return float(np.percentile(tiles.astype(np.float32).std(axis=(1, 3)), 15))


def _smooth(pixels: Gray) -> Gray:
    """Average neighbouring pixels until the paper is even; stops before letters blur."""
    for _ in range(_MAX_SMOOTHING):
        if _noise(pixels) < _EVEN_NOISE:
            break
        wide = np.pad(pixels, 1, mode="edge")
        pixels = np.empty_like(pixels)
        for top in range(0, len(pixels), _BAND):
            band = wide[top : top + _BAND + 2].astype(np.uint16)
            rows = band[:-2] + 2 * band[1:-1] + band[2:]
            smooth = (rows[:, :-2] + 2 * rows[:, 1:-1] + rows[:, 2:] + 8) // 16
            pixels[top : top + _BAND] = smooth
    return pixels


def _despeckle(pixels: Gray) -> Gray:
    """A 3x3 median filter, only for pages with visible salt-and-pepper noise."""
    return _median(pixels) if _speckle_share(pixels) >= _SPECKLE_SHARE else pixels


def _median(pixels: Gray) -> Gray:
    height, width = pixels.shape
    result = pixels.copy()
    # In bands: the nine shifted copies of a full page would take ten times its memory.
    for start in range(1, height - 1, _BAND):
        stop = min(start + _BAND, height - 1)
        stack = np.stack(
            [
                pixels[start + dy : stop + dy, 1 + dx : width - 1 + dx]
                for dy in (-1, 0, 1)
                for dx in (-1, 0, 1)
            ]
        )
        result[start:stop, 1:-1] = np.partition(stack, 4, axis=0)[4]
    return result


def _speckle_share(pixels: Gray) -> float:
    """Share of pixels far from all four neighbours (single-pixel dots)."""
    # Every eighth band tells enough, and a full page of differences would take 100 MB.
    height = pixels.shape[0]
    bands = [pixels[top : top + 34] for top in range(0, height - 33, 272)]
    return float(np.mean([_dots(band) for band in bands]))


def _dots(pixels: Gray) -> float:
    centre = pixels[1:-1, 1:-1].astype(np.int16)
    around = [
        pixels[:-2, 1:-1], pixels[2:, 1:-1], pixels[1:-1, :-2], pixels[1:-1, 2:],
    ]  # fmt: skip
    distance = np.min([np.abs(centre - side.astype(np.int16)) for side in around], axis=0)
    return float((distance > 60).mean())


def long_runs(mask: Mask, length: int) -> Mask:
    """Pixels of horizontal runs of at least ``length`` dark pixels."""
    result = np.zeros(mask.shape, dtype=np.bool_)
    if mask.shape[1] > length:
        for top in range(0, mask.shape[0], _BAND):
            result[top : top + _BAND] = _long_runs(mask[top : top + _BAND], length)
    return result


def _long_runs(mask: Mask, length: int) -> Mask:
    height, width = mask.shape
    sums = np.zeros((height, width + 1), dtype=np.int32)
    np.cumsum(mask, axis=1, out=sums[:, 1:])
    full = (sums[:, length:] - sums[:, :-length]) == length
    # Every full window marks its pixels: a second windowed count over the window starts.
    marks = np.zeros((height, width + length + 1), dtype=np.int32)
    marks[:, length : length + full.shape[1]] = full
    np.cumsum(marks, axis=1, out=marks)
    covered = marks[:, length : length + width] - marks[:, :width]
    return np.asarray(covered > 0, dtype=np.bool_)


def _segments(runs: Mask, *, max_thickness: int) -> list[tuple[int, int, int]]:
    """Merge the rows of each line of ``runs`` into (row, first column, last column)."""
    found: list[list[int]] = []  # first row, last row, start, end
    for row in np.flatnonzero(runs.any(axis=1)):
        padded = np.diff(np.concatenate(([0], runs[row].astype(np.int8), [0])))
        for start, end in zip(np.flatnonzero(padded == 1), np.flatnonzero(padded == -1),
                              strict=True):  # fmt: skip
            for line in reversed(found[-64:]):
                if row - line[1] <= 2 and start <= line[3] + 3 and end >= line[2] - 3:
                    line[1] = int(row)
                    line[2], line[3] = min(line[2], int(start)), max(line[3], int(end))
                    break
            else:
                found.append([int(row), int(row), int(start), int(end)])
    # A thick bar is a chart column or a filled box, not a rule.
    return [((a + b) // 2, s, e) for a, b, s, e in found if b - a < max_thickness]


def _free(
    lines: list[tuple[int, int, int]], mask: Mask, thickness: int
) -> list[tuple[int, int, int]]:
    """Only lines with paper beside them: blurred or bold text also has long dark runs."""
    kept = []
    for position, start, end in lines:
        sides = [position - thickness, position + thickness]
        dark = [mask[row, start:end].mean() for row in sides if 0 <= row < mask.shape[0]]
        if not dark or max(dark) < 0.25:
            kept.append((position, start, end))
    return kept


def take_rulings(image: PageImage) -> Rulings:
    """Find the ruling lines and erase them: Tesseract drops or misreads ruled cells."""
    mask = ink(image.pixels)
    length = max(20, int(_LINE_POINTS * image.dpi / 72))
    thickness = max(4, int(3 * image.dpi / 72))
    horizontal, vertical = long_runs(mask, length), long_runs(mask.T, length).T
    rulings = Rulings(
        horizontal=_free(_segments(horizontal, max_thickness=thickness), mask, thickness),
        vertical=_free(_segments(vertical.T, max_thickness=thickness), mask.T, thickness),
    )
    pad = max(1, round(image.dpi / 150))
    for y, x0, x1 in rulings.horizontal:
        image.pixels[max(0, y - 2 * pad) : y + 2 * pad + 1, max(0, x0 - pad) : x1 + pad] = 255
    for x, y0, y1 in rulings.vertical:
        image.pixels[max(0, y0 - pad) : y1 + pad, max(0, x - 2 * pad) : x + 2 * pad + 1] = 255
    return rulings
