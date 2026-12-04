# v1.5.0 OCR parity and throughput (R15-04)

The docproc OCR operation (`POST /v1/ocr`) against the Python goldens of the R15-01 corpus
(`backend/tests/fixtures/docproc_corpus`). The numbers below are real measurements on one
machine; nothing here is estimated. What could not be measured on that machine is listed
as a procedure in "Still to measure".

## What was measured, and how

The PDFium library is not installed on the development machine, so this run covers the
recognition half of the pipeline: the candidate pages are rendered by PyMuPDF at the corpus
resolution (the same pixels the Python path hands to Tesseract), then recognized by the
service's own page pipeline (`docproc-ocr`: Tesseract through `leptess`, one instance per
pool thread, the bounded page pool, the same text layout and confidence code the service
runs). Rasterization parity (PDFium against MuPDF) is the remaining step, run where PDFium
is installed (see below).

```bash
cd backend && .venv/bin/python scripts/docproc_ocr_pages.py /tmp/docproc-ocr-pages
cd services/docproc && CARGO_BUILD_JOBS=4 cargo build --release -p docproc-ocr --example ocr_parity
./target/release/examples/ocr_parity ../../backend/tests/fixtures/docproc_corpus/golden \
    /tmp/docproc-ocr-pages 1 2 4 8
```

- Date (UTC): 2026-12-03
- Machine: Apple M4, 10 logical cores, macOS; Tesseract 5.5.1, Leptonica 1.86.0 (Homebrew,
  built without OpenMP)
- Corpus: the six scanned PDFs, 19 OCR candidate pages (en, de, es, fr), 300 dpi
- Settings: page segmentation mode 3 (`PSM_AUTO`), source resolution 300

## Parity

Character error rate (CER) is the edit distance over the golden's length. "Normalized" CER
collapses whitespace runs first; the threshold applies to it (`CER_THRESHOLDS` in
`services/docproc/crates/core/src/ocr/parity.rs`: 0.02 for eng, deu, spa, fra).

| Language | Pages | Worst normalized CER | Worst raw CER | Threshold | Result |
|---|---|---|---|---|---|
| eng | 16 | 0.0000 | 0.0000 | 0.02 | pass |
| deu | 1 | 0.0000 | 0.0000 | 0.02 | pass |
| spa | 1 | 0.0020 | 0.0020 | 0.02 | pass |
| fra | 1 | 0.0000 | 0.0000 | 0.02 | pass |

- 18 of 19 pages are byte-identical to the golden text. The one difference (scan_es_1p,
  page 1) is a space: Tesseract reads `es -` where the golden has `es-`.
- Page order and page numbers are identical on every document.
- `OcrQualityStatus` (F299): 0 of 19 pages classify differently. The service computes the
  Python character-density confidence bit for bit (`quality.rs`), and it reports
  Tesseract's own mean word confidence alongside (0.95 on every corpus page), which the
  quality classification does not use.
- Before the text layout fix, raw CER was about 0.006 on every page: Tesseract separates
  paragraphs with an empty line, MuPDF emits one line per text line. The service now drops
  blank lines (`mupdf_lines`), which is what made the texts identical.

## Throughput

Wall time of the whole corpus (19 pages in 6 documents, one document at a time, as one
worker sends them) and of the 12-page document alone, by recognition pool size
(`DOCPROC_OCR_THREADS`). Tesseract instances were warm (one run before the timed one), as
in a long-running service.

| Pool threads | Corpus wall (s) | Corpus pages/s | 12-page document wall (s) | 12-page document pages/s |
|---|---|---|---|---|
| 1 | 5.021 | 3.8 | 3.088 | 3.9 |
| 2 | 3.294 | 5.8 | 1.613 | 7.4 |
| 4 | 2.367 | 8.0 | 0.862 | 13.9 |
| 8 | 2.144 | 8.9 | 0.648 | 18.5 |

For comparison, the R15-01 baseline measured the Python path (PyMuPDF rendering plus
Tesseract, one page at a time) at 3.9 pages/s on the same machine and corpus, rendering
included.

- One thread matches the Python path: the gain comes from page parallelism, as the plan
  expected. A multi-page scan scales close to linearly up to four threads (13.9 pages/s,
  3.6x) and keeps gaining at eight (18.5 pages/s, 4.7x).
- The whole corpus scales less (8.0 pages/s at four threads) because four of its six
  documents have one page: parallelism is per document, and a one-page document cannot
  use more than one thread. Several workers sending documents at once share the pool
  (`DOCPROC_MAX_CONCURRENT_JOBS`), which this single-sender run does not show.
- Not included here: PDFium rendering time (the run reads pre-rendered pages) and the HTTP
  and object-storage round trips.
- DPI and preprocessing: with text identical on 18 of 19 pages at the Python settings
  (300 dpi, no deskew or binarization beyond Tesseract's own), nothing in this baseline
  calls for changing either; the service keeps the Python settings.

## Choices this measurement fixed

- Page segmentation mode 3 (`PSM_AUTO`). Mode 6 (single block, the API default) gave the
  same CER on this corpus; mode 3 is the `tesseract` command's default and
  segments multi-column scans, so it is the one kept.
- Pages go to Tesseract as raw grey pixels. Handing an encoded image (PGM) through
  Leptonica's in-memory reader cost about 0.3 s per 300 dpi page, more than recognition
  itself (about 0.2 s), and made the first measurement twice as slow as Python.
- `OMP_THREAD_LIMIT=1` in the image: Debian's Tesseract uses OpenMP; with the service
  parallelizing across pages, OpenMP threads per page would oversubscribe the CPUs.

## Behaviour differences from the Python path

- Per-page budget: `run_ocr` accepts `page_timeout_seconds` but never enforces it. The
  service fails a page whose rendering plus recognition exceeds `page_timeout_ms`
  (`page_timeout`, empty text). The wait for a pool thread behind other jobs is not counted,
  so contention alone does not drop text the Python path would keep. Watch
  `rudix_docproc_ocr_pages_total{outcome="page_timeout"}` in the shadow phase.
- Unreadable PDF: both paths fail every page and report `avg_confidence` 0.0 (the service
  matches the Python open-failure branch; other all-failed documents report `null` on both).
- Retries: a stored result is reused only when no page failed for a transient reason
  (`page_timeout`, `recognize_failed`, `cancelled`) or hit the pixel limit
  (`page_too_large`, since `DOCPROC_MAX_PAGE_PIXELS` is not part of the options digest);
  otherwise OCR runs again, as the Python path recomputes every attempt.
- Warning text in the OCR quality snapshot: the worker keeps the Python wording around the
  service's fixed code (`OCR failed on page N: <code>`, `PDF open failed: pdf_open_failed`).
  Where the Python path appends the exception message, the service sends only the code, so
  the text after the colon differs; the fingerprint does not include warnings.
- Tesseract instance reuse: each pool thread keeps one instance per language set across
  pages, documents, and organizations (the Python path starts a fresh one per page). So
  that no state carries over, the adaptive classifier (`classify_enable_learning`,
  `classify_enable_adaptive_matcher`) and the document dictionary
  (`tessedit_enable_doc_dict`) are off. With the LSTM engine the traineddata selects by
  default this changes no output: a fresh Python instance has nothing adapted or in its
  document dictionary while it recognizes a page. `tesseract_tests.rs` checks that a page
  recognized after other pages on the same thread reads exactly as on a fresh instance.

## Still to measure (procedures)

1. Rasterization parity with PDFium. In the docproc image, or anywhere PDFium is installed:

   ```bash
   cd services/docproc
   DOCPROC_PDFIUM_LIBRARY=/opt/pdfium/lib/libpdfium.so \
     cargo test -p docproc-ocr --test pdfium_parity -- --nocapture
   ```

   The test OCRs the six corpus scans end to end (PDFium, then Tesseract) and fails when a
   page exceeds the CER threshold of its language or the page order differs. It skips
   languages whose traineddata is missing and says so. Record the outcome here.
2. End-to-end latency through the service (HTTP, object storage, PDFium) and the shadow
   diff rate on real documents: staging, `INGEST_OCR_ENGINE=shadow`, then
   `rudix_docproc_shadow_total{stage="ocr"}` and the pipeline-explorer `docproc` events.
   This belongs to the R15-08 rollout; no staging number is recorded here.
3. Linux and the Debian Tesseract build: repeat the throughput table in the image (same
   commands, `OMP_THREAD_LIMIT=1`) before choosing `DOCPROC_OCR_THREADS` for production.
