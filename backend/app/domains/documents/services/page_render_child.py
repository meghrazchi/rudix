"""Draw PDF pages in a process of their own: ``python -I <this file>``.

An uploaded PDF is untrusted input for a native library, so it is never opened in the API
process. The request is one JSON value on standard input, the reply one on standard output:
for each page a JPEG and the words with their boxes, as fractions of the page as displayed
(rotation and crop applied), origin top left. This file imports nothing of the application.
"""

from __future__ import annotations

import base64
import json
import os
import resource
import sys
from typing import Any

MAX_SIDE_PIXELS = 1600
MAX_ZOOM = 2.0
JPEG_QUALITY = 80


def page_words(fitz: Any, page: Any) -> list[list[Any]]:
    """Words in reading order: ``[x0, y0, x1, y1, word, line]``."""
    width, height = page.rect.width, page.rect.height
    words = []
    for x0, y0, x1, y1, word, block, line, _ in page.get_text("words"):
        # Words come in the coordinates of the unrotated page.
        left, top, right, bottom = fitz.Rect(x0, y0, x1, y1) * page.rotation_matrix
        words.append(
            [
                round(min(1.0, max(0.0, left / width)), 5),
                round(min(1.0, max(0.0, top / height)), 5),
                round(min(1.0, max(0.0, right / width)), 5),
                round(min(1.0, max(0.0, bottom / height)), 5),
                word,
                f"{block}:{line}",
            ]
        )
    return words


def render(fitz: Any, path: str, numbers: list[int]) -> list[dict[str, Any]]:
    pages = []
    with fitz.open(path) as document:
        for number in numbers:
            if not 1 <= number <= document.page_count:
                continue
            page = document[number - 1]
            longest = max(page.rect.width, page.rect.height, 1.0)
            zoom = min(MAX_ZOOM, MAX_SIDE_PIXELS / longest)
            image = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), alpha=False)
            pages.append(
                {
                    "page_number": number,
                    "width": image.width,
                    "height": image.height,
                    "jpeg": base64.b64encode(
                        image.tobytes("jpeg", jpg_quality=JPEG_QUALITY)
                    ).decode("ascii"),
                    "words": page_words(fitz, page),
                }
            )
    return pages


def main() -> int:
    # Native libraries print; the reply keeps the real standard output to itself.
    reply = os.fdopen(os.dup(1), "wb")
    os.dup2(2, 1)
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    request = json.load(sys.stdin.buffer)
    seconds = int(request["cpu_seconds"])
    resource.setrlimit(resource.RLIMIT_CPU, (seconds, seconds))
    import fitz  # type: ignore[import-untyped]

    pages = render(fitz, request["path"], request["pages"])
    reply.write(json.dumps(pages).encode("ascii"))
    reply.close()
    return 0


if __name__ == "__main__":  # pragma: no cover - runs in the child process
    raise SystemExit(main())
