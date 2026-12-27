"""Pictures and word boxes of PDF pages, made by a short-lived child process."""

from __future__ import annotations

import asyncio
import json
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from app.domains.documents.services.source_regions import Box
from app.domains.documents.services.text_anchor import find_folded, fold_char

_CHILD = Path(__file__).with_name("page_render_child.py")
TIMEOUT_SECONDS = 15
# Each child holds one PDF; more requests wait their turn.
MAX_CHILDREN = 2


class PageRenderError(Exception):
    """The pages could not be drawn (unreadable file, time limit, crash)."""


@dataclass(frozen=True)
class PageWord:
    box: Box
    text: str
    line: str


@dataclass(frozen=True)
class RenderedPage:
    page_number: int
    width: int
    height: int
    jpeg_base64: str
    words: tuple[PageWord, ...]


class PageRenderer:
    def __init__(self) -> None:
        self._slots = asyncio.Semaphore(MAX_CHILDREN)

    async def render(self, path: Path, page_numbers: Sequence[int]) -> list[RenderedPage]:
        request = {"path": str(path), "pages": list(page_numbers), "cpu_seconds": TIMEOUT_SECONDS}
        async with self._slots:
            process = await asyncio.create_subprocess_exec(
                sys.executable,
                "-I",
                str(_CHILD),
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
                env={},
            )
            try:
                output, _ = await asyncio.wait_for(
                    process.communicate(json.dumps(request).encode()), TIMEOUT_SECONDS
                )
            except TimeoutError as exc:
                raise PageRenderError("timeout") from exc
            finally:
                # Also when the request was cancelled: the child must not outlive it.
                if process.returncode is None:
                    process.kill()
                    await process.wait()
        if process.returncode != 0:
            raise PageRenderError(f"exit {process.returncode}")
        return [
            RenderedPage(
                page_number=page["page_number"],
                width=page["width"],
                height=page["height"],
                jpeg_base64=page["jpeg"],
                words=tuple(
                    PageWord((x0, y0, x1, y1), text, line)
                    for x0, y0, x1, y1, text, line in page["words"]
                ),
            )
            for page in json.loads(output)
        ]


def quote_boxes(
    words: Sequence[PageWord], quote: str, *, before: str = "", after: str = ""
) -> list[Box]:
    """One box per line of ``quote`` among the page's words; empty when its place is unsure."""

    def folded(text: str) -> str:
        return "".join(map(fold_char, text))

    texts = [folded(word.text) for word in words]
    match = find_folded("".join(texts), folded(quote), before=folded(before), after=folded(after))
    if match is None:
        return []
    boxes: list[Box] = []
    line: str | None = None
    offset = 0
    for word, text in zip(words, texts, strict=True):
        begin, offset = offset, offset + len(text)
        if not text or offset <= match[0] or begin >= match[1]:
            continue
        x0, y0, x1, y1 = word.box
        if boxes and word.line == line:
            left, top, right, bottom = boxes[-1]
            boxes[-1] = min(left, x0), min(top, y0), max(right, x1), max(bottom, y1)
        else:
            boxes.append(word.box)
        line = word.line
    return boxes
