#!/usr/bin/env python3
"""Write distinct text PDFs for the ``target`` ingestion run (R10-03). Standard library only.

    python3 ci/load/make_ingest_pdf.py --pages 50 --count 20 --out-dir ci/load/results/pdfs
    export RUDIX_LOAD_INGEST_FILE=ci/load/results/pdfs

Each file has ``--pages`` pages of plain Helvetica text and a unique marker, so duplicate
detection does not reject repeated uploads. The text is synthetic; no real document is used.
"""

from __future__ import annotations

import argparse
import uuid
from pathlib import Path

LINES_PER_PAGE = 40
SENTENCES = (
    "Refund policy: customers may request a refund within 30 days of purchase.",
    "Retention: support tickets are kept for 24 months, then deleted.",
    "Incident response is owned by the platform operations team.",
    "Access to a collection is requested through the workspace administrator.",
)


def _escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def page_stream(page: int, marker: str) -> bytes:
    lines = [f"Load test document {marker}, page {page}."]
    lines += [SENTENCES[(page + i) % len(SENTENCES)] for i in range(LINES_PER_PAGE - 1)]
    body = ["BT", "/F1 10 Tf", "14 TL", "50 780 Td"]
    for line in lines:
        body.append(f"({_escape(line)}) Tj T*")
    body.append("ET")
    return "\n".join(body).encode("latin-1")


def build_pdf(pages: int, marker: str) -> bytes:
    """A valid PDF 1.4 with ``pages`` text pages (catalog, pages tree, one font)."""
    if pages < 1:
        raise ValueError("pages must be at least 1")
    page_ids = [4 + 2 * i for i in range(pages)]
    objects: dict[int, bytes] = {
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        2: (
            f"<< /Type /Pages /Kids [{' '.join(f'{p} 0 R' for p in page_ids)}] /Count {pages} >>"
        ).encode(),
        3: b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    }
    for index, page_id in enumerate(page_ids, start=1):
        stream = page_stream(index, marker)
        objects[page_id] = (
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            f"/Resources << /Font << /F1 3 0 R >> >> /Contents {page_id + 1} 0 R >>"
        ).encode()
        objects[page_id + 1] = (
            f"<< /Length {len(stream)} >>\nstream\n".encode() + stream + b"\nendstream"
        )
    out = bytearray(b"%PDF-1.4\n")
    offsets: dict[int, int] = {}
    for number in sorted(objects):
        offsets[number] = len(out)
        out += f"{number} 0 obj\n".encode() + objects[number] + b"\nendobj\n"
    xref = len(out)
    size = max(objects) + 1
    out += f"xref\n0 {size}\n0000000000 65535 f \n".encode()
    for number in range(1, size):
        out += f"{offsets[number]:010d} 00000 n \n".encode()
    out += f"trailer\n<< /Size {size} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(out)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("--pages", type=int, default=50)
    parser.add_argument("--count", type=int, default=20)
    parser.add_argument("--out-dir", required=True)
    args = parser.parse_args(argv)
    if args.pages < 1 or args.count < 1:
        parser.error("--pages and --count must be at least 1")
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    for index in range(args.count):
        marker = uuid.uuid4().hex
        (out_dir / f"ingest-{index:03d}.pdf").write_bytes(build_pdf(args.pages, marker))
    print(f"wrote {args.count} PDFs of {args.pages} pages to {out_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
