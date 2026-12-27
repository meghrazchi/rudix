"""Pages of a PDF drawn in a child process, and the boxes of a quote on them."""

from __future__ import annotations

import io
import json
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import fitz  # type: ignore[import-untyped]
import pytest

from app.domains.documents.services import page_render, page_render_child
from app.domains.documents.services.page_render import (
    PageRenderer,
    PageRenderError,
    PageWord,
    quote_boxes,
)


def write_pdf(path: Path, pages: list[str], *, rotation: int = 0) -> Path:
    document = fitz.open()
    for text in pages:
        page = document.new_page()
        page.insert_text((60, 100), text.split("\n"), fontsize=11)
        page.set_rotation(rotation)
    document.save(path)
    document.close()
    return path


@pytest.mark.asyncio
async def test_pages_are_drawn_with_their_words(tmp_path: Path) -> None:
    path = write_pdf(tmp_path / "a.pdf", ["First page", "Leave is twenty\ndays per year"])
    [page] = await PageRenderer().render(path, [2, 9])
    assert (page.page_number, page.width < page.height) == (2, True)
    assert page.jpeg_base64.startswith("/9j/")
    boxes = quote_boxes(page.words, "twenty days")
    assert len(boxes) == 2  # one per line
    assert boxes[0][1] < boxes[1][1] and boxes[0][0] > boxes[1][0]


@pytest.mark.asyncio
async def test_unreadable_file_and_time_limit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    broken = tmp_path / "b.pdf"
    broken.write_bytes(b"not a pdf")
    with pytest.raises(PageRenderError, match="exit"):
        await PageRenderer().render(broken, [1])
    slow = tmp_path / "slow.py"
    slow.write_text("import time\ntime.sleep(30)\n")
    monkeypatch.setattr(page_render, "_CHILD", slow)
    monkeypatch.setattr(page_render, "TIMEOUT_SECONDS", 0.2)
    with pytest.raises(PageRenderError, match="timeout"):
        await PageRenderer().render(broken, [1])


def test_boxes_follow_the_rotation_of_the_page(tmp_path: Path) -> None:
    path = write_pdf(tmp_path / "r.pdf", ["Turned"], rotation=90)
    [page] = page_render_child.render(fitz, str(path), [0, 1])
    assert page["width"] > page["height"]
    x0, y0, x1, y1, word, _ = page["words"][0]
    # Written near the top left, the word stands upright near the top right when turned.
    assert word == "Turned" and x0 > 0.8 and y0 < 0.2 and x1 - x0 < y1 - y0


def test_child_answers_on_standard_output(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    path = write_pdf(tmp_path / "c.pdf", ["Hello"])
    reply = tmp_path / "reply"
    request = json.dumps({"path": str(path), "pages": [1], "cpu_seconds": 5}).encode()
    limits: list[Any] = []
    monkeypatch.setattr(sys, "stdin", SimpleNamespace(buffer=io.BytesIO(request)))
    # The limits and descriptors of the test process itself must stay as they are.
    monkeypatch.setattr(
        page_render_child,
        "resource",
        SimpleNamespace(
            RLIMIT_CORE=1, RLIMIT_CPU=2, setrlimit=lambda name, value: limits.append((name, value))
        ),
    )
    monkeypatch.setattr(
        page_render_child,
        "os",
        SimpleNamespace(
            dup=lambda _fd: 1, dup2=lambda _a, _b: None, fdopen=lambda _fd, _mode: reply.open("wb")
        ),
    )
    assert page_render_child.main() == 0
    assert limits == [(1, (0, 0)), (2, (5, 5))]
    assert json.loads(reply.read_text())[0]["words"][0][4] == "Hello"


def test_quote_boxes_need_a_certain_place() -> None:
    words = [
        PageWord((0.1, 0.1, 0.2, 0.2), "same", "0:0"),
        PageWord((0.2, 0.1, 0.3, 0.2), "--", "0:0"),
        PageWord((0.3, 0.1, 0.4, 0.2), "text", "0:0"),
        PageWord((0.1, 0.3, 0.2, 0.4), "same", "0:1"),
    ]
    assert quote_boxes(words, "same") == []
    assert quote_boxes(words, "same", before="text") == [(0.1, 0.3, 0.2, 0.4)]
    assert quote_boxes(words, "same text") == [(0.1, 0.1, 0.4, 0.2)]
