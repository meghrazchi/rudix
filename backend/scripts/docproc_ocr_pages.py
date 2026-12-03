"""Render the OCR candidate pages of the docproc parity corpus as grey PGM images (R15-04).

The Rust parity example (``services/docproc/crates/ocr/examples/ocr_parity.rs``) recognizes
these images with the service's Tesseract pipeline and compares the text with the Python
goldens. PyMuPDF renders them at the corpus resolution, so both engines recognize the same
pixels; rasterization parity (PDFium against MuPDF) is measured in the image, where PDFium
is installed.

Usage (from ``backend/``)::

    .venv/bin/python scripts/docproc_ocr_pages.py /tmp/docproc-ocr-pages
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pymupdf  # type: ignore[import-untyped]

CORPUS = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "docproc_corpus"


def render(out_dir: Path) -> int:
    """Writes ``<file>.p<page>.pgm`` for every OCR candidate page; returns the page count."""
    dpi = int(json.loads((CORPUS / "manifest.json").read_text())["params"]["ocr_dpi"])
    out_dir.mkdir(parents=True, exist_ok=True)
    written = 0
    for golden in sorted((CORPUS / "golden").glob("*.json")):
        data = json.loads(golden.read_text())
        ocr = data.get("ocr") or {}
        if not ocr.get("pages"):
            continue
        with pymupdf.open(CORPUS / "files" / data["name"]) as document:
            for page_number in ocr["candidate_pages"]:
                pixmap = document[page_number - 1].get_pixmap(dpi=dpi, colorspace=pymupdf.csGRAY)
                pixmap.save(out_dir / f"{data['name']}.p{page_number}.pgm")
                written += 1
    return written


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("usage: docproc_ocr_pages.py <output_dir>")
    print(f"rendered {render(Path(sys.argv[1]))} pages")
