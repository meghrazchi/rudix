"""Export the page geometry of the docproc parity corpus PDFs as JSON (R15-05).

The Rust parity example (``services/docproc/crates/pdf/examples/extract_parity.rs``) runs the
service's page analysis (blocks, tables, classification inputs) on this geometry and compares
the result with the Python goldens. PyMuPDF supplies the geometry here, so the example
measures the analysis alone; reader parity (PDFium against MuPDF) is measured in the image,
where PDFium is installed (``crates/pdf/tests/pdfium_parity.rs``).

Per page: ``width``, ``height``, ``rotation``; ``glyphs`` from ``get_texttrace`` as
``[char, origin x, baseline y, advance, font size, ascender, descender]``; ``paths`` from
``get_drawings`` (lines, rectangles, quads, curves); ``images`` as the box of each image of
``get_images`` (``null`` when unknown).

Usage (from ``backend/``)::

    .venv/bin/python scripts/docproc_pdf_geometry.py /tmp/docproc-pdf-geometry
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import pymupdf  # type: ignore[import-untyped]

CORPUS = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "docproc_corpus"
MAX_PAGES = 500


def _rect(rect: Any) -> dict[str, float]:
    return {"x0": rect.x0, "y0": rect.y0, "x1": rect.x1, "y1": rect.y1}


def _point(point: Any) -> dict[str, float]:
    return {"x": point.x, "y": point.y}


def _item(item: tuple[Any, ...]) -> dict[str, Any]:
    kind = item[0]
    if kind == "l":
        return {"k": "line", "a": _point(item[1]), "b": _point(item[2])}
    if kind == "re":
        return {"k": "rect", "r": _rect(item[1])}
    if kind == "qu":
        quad = item[1]
        return {"k": "quad", "q": [_point(p) for p in (quad.ul, quad.ur, quad.ll, quad.lr)]}
    return {"k": "curve"}


def _glyphs(page: Any) -> list[list[Any]]:
    glyphs: list[list[Any]] = []
    for span in page.get_texttrace():
        size, ascender, descender = span["size"], span["ascender"], span["descender"]
        for code, _glyph, origin, bbox in span["chars"]:
            char = chr(code) if code >= 0 else "�"
            advance = bbox[2] - bbox[0]
            glyphs.append([char, origin[0], origin[1], advance, size, ascender, descender])
    return glyphs


def _images(page: Any) -> list[dict[str, float] | None]:
    boxes: list[dict[str, float] | None] = []
    for image in page.get_images(full=True):
        try:
            box = page.get_image_bbox(image)
        except Exception:
            box = None
        ok = isinstance(box, pymupdf.Rect) and not box.is_empty
        boxes.append(_rect(box) if ok else None)
    return boxes


def page_geometry(page: Any) -> dict[str, Any]:
    """One page in the layout of ``docproc_core::extract::PageGeometry``."""
    return {
        "width": page.rect.width,
        "height": page.rect.height,
        "rotation": page.rotation,
        "glyphs": _glyphs(page),
        "paths": [
            {
                "rect": _rect(path["rect"]),
                "closed": bool(path.get("closePath")),
                "items": [_item(item) for item in path["items"]],
            }
            for path in page.get_drawings()
        ],
        "images": _images(page),
    }


def export(out_dir: Path) -> int:
    """Writes ``<file>.json`` for every PDF that opens without a password; returns pages."""
    out_dir.mkdir(parents=True, exist_ok=True)
    written = 0
    for path in sorted((CORPUS / "files").glob("*.pdf")):
        try:
            document = pymupdf.open(path)
        except Exception:
            continue
        with document:
            if document.needs_pass:
                continue
            page_count = len(document)
            pages = [page_geometry(document[i]) for i in range(min(page_count, MAX_PAGES))]
        record = {"name": path.name, "page_count": page_count, "pages": pages}
        (out_dir / f"{path.name}.json").write_text(json.dumps(record))
        written += len(pages)
    return written


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("usage: docproc_pdf_geometry.py <output_dir>")
    print(f"exported {export(Path(sys.argv[1]))} pages")
