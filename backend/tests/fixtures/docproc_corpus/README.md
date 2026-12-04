# Document-processing parity corpus (1.5.0, R15-01)

Synthetic, licence-clean inputs and the outputs the Python ingestion implementation
produces for them. The Rust service (`services/docproc`, R15-04 to R15-06) must reproduce
these outputs before any stage switches to it.

- `files/`: 35 generated files (generator: `backend/scripts/docproc_corpus/builder.py`).
  Native and scanned PDFs in en, de, es, fr; multi-column and ruled-table PDFs; a mixed
  native and scanned PDF; a 200-page text PDF and a 12-page scan; DOCX with tables and
  links; TXT in UTF-8, UTF-8 with BOM, UTF-16, Latin-1, and cp1252; PII, control-character,
  and prompt-injection text; and hostile files (truncated, garbage, empty, header-only,
  encrypted, oversized page, zip bomb, fake archive).
- `manifest.json`: file list, tags, languages, sizes, SHA-256, and the fixed parameters
  (chunk size and overlap, tokenizer, OCR dpi, DLP policy).
- `golden/<file>.json`: per file, the extraction pages (text, character count, hash), the
  structured-PDF blocks and tables, OCR pages and confidences, the cleaned pages and
  cleaning statistics, language, DLP findings (counts only), token counts, and the chunks of
  every chunking strategy (index, page, token count, hash; no chunk text).

Parity rules: chunks, token counts, hashes, DLP findings, cleaning statistics, and language
must match exactly. OCR text matches within a similarity threshold (Tesseract output can
differ by version); downstream OCR outputs are compared exactly only when the OCR text is
identical. Error entries record the safe error class and message the Python path raises.

Commands (from `backend/`):

    python scripts/build_docproc_corpus.py verify   # files against the manifest
    python scripts/build_docproc_corpus.py golden   # refresh golden outputs from the files
    python scripts/build_docproc_corpus.py build    # regenerate everything (reviewed change)

The golden outputs change only with a deliberate change of the Python implementation;
`tests/test_docproc_corpus_r15_01.py` fails otherwise.

The text stages (R15-06) reuse the small files' extracted pages, with OCR merged, together
with hand-written edge cases. From them they build
`services/docproc/crates/text/tests/fixtures/python_parity.json`, which the Rust crate is
tested against:

    python scripts/docproc_text_parity.py fixtures   # regenerate the text parity fixture
    python scripts/docproc_text_parity.py patterns   # regenerate the docproc DLP patterns
    python scripts/docproc_text_parity.py check      # both are current

A change to these golden files, to the text stages, or to the DLP patterns must regenerate
both outputs. `tests/test_docproc_text_patterns_r15_06.py` fails otherwise.
