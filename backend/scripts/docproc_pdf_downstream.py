"""Downstream parity of docproc PDF extraction (R15-05): same sections, chunks, and citation
page numbers as the Python path.

Reads the results the Rust parity example wrote
(``services/docproc/crates/pdf/examples/extract_parity.rs``), converts each with the
worker's own converter (``parse_extract_result``, as ``rust`` mode does), and compares with
the Python advanced extraction of the same corpus file: page sections (text and character
count), then chunks of the cleaned sections for the ``page_aware`` and ``token_recursive``
strategies (count, page numbers, and chunk hashes).

Usage (from ``backend/``)::

    .venv/bin/python -m scripts.docproc_pdf_downstream /tmp/rust-results
"""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path
from typing import Any

# First: the corpus package sets the placeholder settings the app modules need to import.
from scripts.docproc_corpus.golden import (
    PARAMS,
    ExtractedSection,
    _chunk_record,
    clean_extracted_sections,
    extract_document,
)

CORPUS = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "docproc_corpus"
STRATEGIES = ("page_aware", "token_recursive")


def rust_sections(raw: bytes) -> list[ExtractedSection]:
    """A stored docproc result as the sections ``rust`` mode writes."""
    from app.workers.ingestion.docproc_extract import parse_extract_result

    document = json.loads(raw)
    manifest = {
        "result_bytes": len(raw),
        "result_sha256": hashlib.sha256(raw).hexdigest(),
        "pages": [{"page_number": page["page_number"]} for page in document["pages"]],
    }
    result = parse_extract_result(raw, manifest, min_chars_per_page=PARAMS["min_chars_per_page"])
    return result.to_sections()


def python_sections(path: Path) -> list[ExtractedSection]:
    result = extract_document(
        path,
        file_type="pdf",
        min_chars_per_page=PARAMS["min_chars_per_page"],
        max_pages=PARAMS["pdf_max_pages"],
        enable_table_extraction=True,
        enable_image_extraction=True,
    )
    return result.to_sections()


def _chunks(sections: list[ExtractedSection]) -> dict[str, Any]:
    cleaned, _stats = clean_extracted_sections(sections)
    if not any(section.text for section in cleaned):
        return {}
    return {strategy: _chunk_record(strategy, cleaned) for strategy in STRATEGIES}


def compare(rust_dir: Path) -> bool:
    print(
        "| File | Sections equal | Strategy | Chunks (Rust / Python) | Pages equal | Hashes equal |"
    )
    print("|---|---|---|---|---|---|")
    all_equal = True
    for result_path in sorted(rust_dir.glob("*.pdf.json")):
        name = result_path.name.removesuffix(".json")
        rust = rust_sections(result_path.read_bytes())
        python = python_sections(CORPUS / "files" / name)
        same_sections = [(s.page_number, s.text, s.char_count) for s in rust] == [
            (s.page_number, s.text, s.char_count) for s in python
        ]
        all_equal &= same_sections
        rust_chunks, python_chunks = _chunks(rust), _chunks(python)
        if not python_chunks and not rust_chunks:
            print(f"| {name} | {same_sections} | - | 0 / 0 (no text) | - | - |")
            continue
        for strategy in STRATEGIES:
            ours = rust_chunks.get(strategy, {}).get("chunks", [])
            theirs = python_chunks.get(strategy, {}).get("chunks", [])
            pages = [c["page_number"] for c in ours] == [c["page_number"] for c in theirs]
            hashes = [c["chunk_hash"] for c in ours] == [c["chunk_hash"] for c in theirs]
            all_equal &= pages and hashes and len(ours) == len(theirs)
            print(
                f"| {name} | {same_sections} | {strategy} | {len(ours)} / {len(theirs)} "
                f"| {pages} | {hashes} |"
            )
    return all_equal


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("usage: python -m scripts.docproc_pdf_downstream <rust_results_dir>")
    equal = compare(Path(sys.argv[1]))
    print(f"\ndownstream equal: {equal}")
    sys.exit(0 if equal else 1)
