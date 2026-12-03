# v1.5.0 PDF extraction parity (R15-05)

The docproc PDF extraction operation (`POST /v1/extract`) against the Python goldens of the
R15-01 corpus (`backend/tests/fixtures/docproc_corpus`). The numbers below are real
measurements on one machine; nothing here is estimated. What could not be measured on that
machine is listed as a procedure in "Still to measure".

## What was measured, and how

PDFium is not installed on the development machine, so this run covers the analysis half of
the operation: PyMuPDF exports each page's geometry (glyphs with origin, advance, size,
ascender and descender; vector paths; image boxes), then the service's own page analysis
(`docproc_core::extract::analyze_page`: MuPDF's line and block rules, the ruled-table port of
PyMuPDF's `find_tables`, the whitespace-grid detector, classification inputs, reading order)
runs on it. The reader half (PDFium against MuPDF) runs where PDFium is installed (see
below).

```bash
cd backend && .venv/bin/python scripts/docproc_pdf_geometry.py /tmp/geometry
cd services/docproc && CARGO_BUILD_JOBS=4 cargo build --release -p docproc-pdf --example extract_parity
./target/release/examples/extract_parity /tmp/geometry \
    ../../backend/tests/fixtures/docproc_corpus /tmp/rust-results
cd backend && .venv/bin/python -m scripts.docproc_pdf_downstream /tmp/rust-results
```

- Date (UTC): 2026-12-03
- Machine: Apple M4, 10 logical cores, macOS; PyMuPDF 1.28 (the Python path's version)
- Corpus: the 15 PDFs that open without a password (237 pages: text in en, de, es, fr,
  two-column layout, ruled tables, scans, a mixed native and scanned file, a 200-page text
  file, the page-bomb and truncated hostile files)
- Settings: the backend's (`min_chars_per_page` 30, `max_pages` 500, tables and images on,
  whitespace tables off)

## Parity

| Check | Result |
|---|---|
| Page count | 15 of 15 documents equal |
| Block text after normalization (SHA-256 of the stripped text, per block, in order) | 873 of 873 blocks equal; 237 of 237 pages equal (blocks, characters, OCR flag, image count, tables) |
| Block boxes | largest difference 0.05 pt (the goldens round to 0.1) |
| Tables | 2 found, 2 in the goldens, markdown identical; cell agreement 44 of 44 (1.000) |
| Route | no corpus document routed to Python |
| Downstream: sections | page text and character count identical on all 15 documents |
| Downstream: chunks | `page_aware` and `token_recursive` chunk counts, citation page numbers, and chunk hashes identical on all 15 documents (for example 200 and 33 chunks for the 200-page file) |

The downstream check converts each Rust result with the worker's own converter
(`parse_extract_result`, as `INGEST_PDF_ENGINE=rust` does), so it also covers the
conversion. `backend/tests/test_docproc_extract_stage_r15_05.py` runs whole ingestion tasks
with a docproc result and checks the same chunks, page numbers, and per-page snapshot as the
Python run.

## Analysis throughput

Wall time of the page analysis alone (no PDF reading, no HTTP or storage), best of three
after a warm-up, by pool size (`DOCPROC_EXTRACT_THREADS`):

| Pool threads | Corpus pages | Corpus wall (ms) | Corpus pages/s | 200-page file wall (ms) | 200-page file pages/s |
|---|---|---|---|---|---|
| 1 | 237 | 2.2 | 107,111 | 1.8 | 109,379 |
| 2 | 237 | 1.2 | 191,078 | 1.1 | 187,463 |
| 4 | 237 | 1.1 | 206,154 | 1.0 | 199,734 |
| 8 | 237 | 0.8 | 286,925 | 0.7 | 269,074 |

For context only (not the same work): the Python advanced extraction, which also opens and
reads the PDF with MuPDF, took 1,055 ms for the 15 files and 954 ms for the 200-page file on
the same machine (best of three). The Rust analysis is not where the service spends its
time. The service's cost is in PDFium reading the pages, which runs on one thread per job,
and that has not been measured here (see below).

## Choices this measurement fixed

- Text blocks follow MuPDF's structured-text rules (space, line, and paragraph thresholds
  in font-size units; a synthetic space unless the previous character was one), measured
  from the content-stream glyphs. A prototype matched PyMuPDF's `get_text("dict")` blocks on
  the first five pages of every corpus PDF (35 pages) before the port.
- Ruled tables port PyMuPDF 1.28's `find_tables` (`lines` strategy, text-bearing path
  clusters, pdfplumber edge snapping, joining, intersections, cells, tables, and
  `Table.extract`), quirks included, so markdown matches cell for cell.
- Section text keeps content-stream order (the Python order). `reading_order` (XY-cut) is
  an additional field of each block in the result; nothing downstream reads it yet.
- Whitespace-grid tables are only counted (`whitespace_candidates`) unless the request sets
  `whitespace_tables`: the Python path does not detect unruled tables, so emitting them
  would change the text and chunks.

## Routing to the Python path

A document goes back to the Python path (per document, `rudix_docproc_fallback_total{stage="pdf",reason}`
and the pipeline event, and on the service `rudix_docproc_extract_routes_total{reason}`)
when any page has:

- `table_low_confidence`: a ruled table whose grid is incomplete (merged cells, confidence
  0.6) or with a character across a cell border (0.5), below the threshold 0.8;
- `table_too_complex`: more than 5,000 path boxes, 4,000 intersections, or 4 million edge
  pairs (the bounded port stops instead of running quadratic work);
- `rotated_page`: a page rotation (MuPDF and PDFium report rotated geometry differently);
- `page_too_complex`: more than 200,000 glyphs or path segments on one page;
- `form_content`: vector paths or images inside form XObjects (not placed by the reader);
- `page_limit`: `DOCPROC_MAX_PAGES` is below the backend's `PDF_EXTRACTION_MAX_PAGES`.

## Behaviour differences from the Python path

- Encrypted PDF: the service answers `pdf_encrypted`; the worker fails the stage with
  `PDF_ENCRYPTED` (same code and message as the Python path) without running Python.
- PDF PDFium cannot open: `pdf_malformed`; the worker runs the Python path (PyMuPDF repairs
  more files, for example the truncated corpus file), which fails with
  `TEXT_EXTRACTION_FAILED` if it cannot open it either.
- A page PDFium cannot read, or whose analysis panics, is empty with the warning
  `Page N extraction failed: page_read_failed` (or `analysis_failed`); the Python path
  writes the exception message after the colon.
- `extraction_engine` in the extraction snapshot is `docproc`; table blocks carry
  `extraction_engine` `docproc` and the Python confidence 0.9. Table chunk metadata
  (`table_chunking_service.py`, `workers/ingestion/pages.py`) copies that value, so table
  chunks read `extraction_engine` `docproc` on the rust path and `pymupdf` on the Python
  path. This is intended: it records which engine produced the chunk. Chunk text, token
  counts, chunk counts, and citation page numbers are the same on both paths.
- The legacy (non-advanced) PDF path (`FEATURE_ENABLE_ADVANCED_PDF_EXTRACTION=false`) is not
  reproduced; with it the stage falls back with reason `unsupported`.

## Still to measure (procedures)

1. Reader parity with PDFium. In the docproc image, or anywhere PDFium is installed:

   ```bash
   cd services/docproc
   DOCPROC_PDFIUM_LIBRARY=/opt/pdfium/lib/libpdfium.so \
     cargo test -p docproc-pdf --test pdfium_parity -- --nocapture
   ```

   The test checks page counts against the goldens and the typed open errors (encrypted,
   garbage, header-only, empty), and prints how many pages give the Python blocks and
   tables. Record the printed counts here; differences in glyph metrics between PDFium and
   MuPDF show up as block mismatches.
2. End-to-end latency (PDFium reading, HTTP, object storage) and the shadow diff rate on
   real documents: staging, `INGEST_PDF_ENGINE=shadow`, then
   `rudix_docproc_shadow_total{stage="pdf"}`, `rudix_docproc_extract_routes_total`, and the
   pipeline-explorer `docproc` events. This belongs to the R15-08 rollout; no staging number
   is recorded here.
3. Linux: repeat the analysis table in the image before choosing `DOCPROC_EXTRACT_THREADS`
   for production.
