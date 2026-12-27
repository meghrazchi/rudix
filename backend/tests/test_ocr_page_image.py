"""Image preparation of the word-level OCR engine; needs no Tesseract."""

from __future__ import annotations

import fitz  # type: ignore[import-untyped]
import numpy as np
import pytest

from app.domains.documents.ocr import page_image
from app.domains.documents.ocr.page_image import (
    PageImage,
    clean,
    find_rotation,
    ink,
    long_runs,
    render,
    render_clean,
    take_rulings,
)

LINES = [
    " ".join(["the", "seals", "of", "every", "pump", "are", "inspected", "twice"][n % 5 :])
    + "." * n
    for n in range(12)
]


def _page(*, angle: float = 0, lines: list[str] = LINES) -> fitz.Page:
    page = fitz.open().new_page(width=400, height=300)
    centre = fitz.Point(200, 150)
    for index, text in enumerate(lines):
        page.insert_text((60, 60 + index * 16), text, morph=(centre, fitz.Matrix(angle)))
    return page


def _paper(shade: int = 255, shape: tuple[int, int] = (320, 320)) -> np.ndarray:
    pixels = np.full(shape, shade, dtype=np.uint8)
    pixels[100:110, 40:280:12] = 255 - shade
    return pixels


def test_render_limits_the_pixels_of_huge_pages(monkeypatch: pytest.MonkeyPatch) -> None:
    page = fitz.open().new_page(width=720, height=720)
    assert render(page, dpi=100).pixels.shape == (1000, 1000)
    monkeypatch.setattr(page_image, "MAX_PIXELS", 250_000)
    image = render(page, dpi=100)
    assert image.pixels.size <= 260_000 and image.dpi == pytest.approx(50)


@pytest.mark.parametrize("rotation", [0.0, 90.0, -3.0, 180.0])
def test_boxes_are_reported_on_the_displayed_page(rotation: float) -> None:
    page = fitz.open().new_page(width=400, height=300)
    page.draw_rect((100, 60, 140, 90), fill=(0, 0, 0))
    image = render(page, dpi=144, rotation=rotation)
    ys, xs = np.nonzero(image.pixels < 100)
    box = image.fraction((xs.min(), ys.min(), xs.max() + 1, ys.max() + 1))
    assert box == pytest.approx((0.25, 0.2, 0.35, 0.3), abs=0.02)


def test_a_region_keeps_page_coordinates_and_hides_readable_text() -> None:
    page = fitz.open().new_page(width=400, height=300)
    page.draw_rect((120, 80, 140, 90), fill=(0, 0, 0))
    region = (100.0, 60.0, 200.0, 160.0)
    image = render(page, dpi=144, region=region)
    ys, xs = np.nonzero(image.pixels < 100)
    box = image.fraction((xs.min(), ys.min(), xs.max() + 1, ys.max() + 1))
    assert box == pytest.approx((0.3, 0.267, 0.35, 0.3), abs=0.01)
    hidden = render_clean(page, dpi=144, region=region, hide=[(118.0, 78.0, 142.0, 92.0)])
    assert not ink(hidden.pixels).any()


@pytest.mark.parametrize(("angle", "found"), [(0, 0), (3, 3), (-4, -4), (90, 90), (92, 92)])
def test_find_rotation(angle: float, found: float) -> None:
    rotation = find_rotation(_page(angle=angle))
    # A sideways page may still be upside down; the recognizer sorts that out.
    assert min(abs(rotation - found), abs(abs(rotation) - abs(180 - found))) <= 0.5


def test_find_rotation_of_nearly_empty_and_dense_pages() -> None:
    assert find_rotation(_page(lines=["."])) == 0.0
    page = fitz.open().new_page(width=1500, height=1500)
    for y in range(40, 1460, 12):
        page.insert_text((40, y), "dense text " * 26, fontsize=11)
    assert find_rotation(page) == 0.0


def test_ink_of_a_page_with_one_shade_is_empty() -> None:
    assert not ink(np.full((50, 50), 240, dtype=np.uint8)).any()
    assert not ink(np.tile(np.array([240, 250], dtype=np.uint8), (50, 25))).any()


def test_clean_leaves_a_clean_page_alone() -> None:
    pixels = _paper()
    assert clean(pixels) is pixels
    small = np.zeros((20, 20), dtype=np.uint8)
    assert clean(small) is small


def test_clean_turns_light_text_on_dark_paper_around() -> None:
    result = clean(_paper(20))
    assert np.median(result) > 200 and result[105, 40] < 60


def test_clean_evens_out_a_shadow() -> None:
    shade = np.linspace(1.0, 0.4, 320)[None, :]
    result = clean((_paper() * shade).astype(np.uint8))
    assert result[10, 5] > 210 and result[10, 315] > 210


def test_clean_removes_noise() -> None:
    rng = np.random.default_rng(1)
    noisy = np.clip(_paper(220) + rng.normal(0, 20, (320, 320)), 0, 255).astype(np.uint8)
    assert clean(noisy)[200:300].std() < noisy[200:300].std() / 2
    dots = _paper()
    dots[rng.random(dots.shape) < 0.02] = 0
    assert (clean(dots)[200:300] < 100).mean() < 0.002


def _noisy_page(sigma: float) -> fitz.Page:
    source = _page().get_pixmap(dpi=200, colorspace=fitz.csGRAY)
    rows = np.frombuffer(source.samples, np.uint8).reshape(source.height, source.stride)
    noise = np.random.default_rng(3).normal(0, sigma, rows.shape)
    data = np.clip(rows * 0.6 + 50 + noise, 0, 255).astype(np.uint8)
    page = fitz.open().new_page(width=400, height=300)
    pixmap = fitz.Pixmap(fitz.csGRAY, source.width, source.height, data.tobytes(), False)
    page.insert_image(page.rect, pixmap=pixmap)
    return page


def test_strong_noise_halves_the_resolution() -> None:
    clean_page = render_clean(_page(), dpi=200)
    assert not clean_page.noisy and clean_page.dpi == 200
    some = render_clean(_noisy_page(15), dpi=200)
    assert some.noisy and some.dpi == 200
    strong = render_clean(_noisy_page(60), dpi=200)
    assert strong.noisy and strong.dpi == pytest.approx(100)


def test_the_smoother_reading_has_less_noise() -> None:
    page = _noisy_page(12)
    normal = render_clean(page, dpi=200).pixels[:50]
    assert render_clean(page, dpi=200, smoother=True).pixels[:50].std() < normal.std()


def test_long_runs() -> None:
    mask = np.zeros((3, 40), dtype=np.bool_)
    mask[0, 5:35] = True
    mask[1, 5:14] = True
    runs = long_runs(mask, 20)
    assert runs[0].sum() == 30 and not runs[1:].any()
    assert not long_runs(mask, 40).any()


def _image(pixels: np.ndarray) -> PageImage:
    return PageImage(pixels, 72, 0.0, (400, 300), fitz.Matrix(1, 1))


def test_take_rulings_finds_and_erases_lines_but_no_bars() -> None:
    pixels = np.full((300, 400), 255, dtype=np.uint8)
    pixels[50:52, 20:380] = 0
    pixels[250, 20:200] = 0
    pixels[250, 202:380] = 0  # a small break
    pixels[40:260, 100] = 0
    pixels[120:160, 200:300] = 0  # a bar of a chart
    rulings = take_rulings(_image(pixels))
    assert [line[0] for line in rulings.horizontal] == [50, 250]
    assert rulings.horizontal[1][1:] == (20, 380)
    assert [line[0] for line in rulings.vertical] == [100]
    assert not (pixels[:100] < 255).any() and (pixels[120:160, 200:300] == 0).all()


def test_dark_runs_in_blurred_text_are_not_rulings() -> None:
    pixels = np.full((300, 400), 255, dtype=np.uint8)
    for x in range(20, 300, 4):
        pixels[100:112, x : x + 3] = 0  # letters that run together in one row
    pixels[106, 20:300] = 0
    pixels[0, 20:300] = 0  # a real line at the very edge
    assert [line[0] for line in take_rulings(_image(pixels)).horizontal] == [0]
