# rudix-docproc

The Rust document-processing service (v1.5.0). It takes the CPU-bound parts of ingestion
(OCR, PDF extraction, then chunking and cleaning) out of the Python workers. Plan and
architecture: [`docs/roadmap/V1_5_0_IMPLEMENTATION_PLAN.md`](../../docs/roadmap/V1_5_0_IMPLEMENTATION_PLAN.md).

Status: the service skeleton (R15-02), OCR (R15-04), PDF extraction (R15-05), the text
operations (R15-06), and the security review (R15-07: single-use tokens, fuzzing, threat
model in `docs/11_SECURITY_AND_PRODUCTION_CHECKLIST.md`, "docproc threat model"). Every endpoint authenticates, validates, scopes, and limits a request:
`/v1/ocr` runs OCR (see "OCR" below), `/v1/extract` extracts PDFs (see "PDF extraction"),
and `/v1/normalize-scan` and `/v1/chunk` clean, scan, and chunk staged page text (see "Text
operations"). The Python path stays the default and the fallback: workers call the service only when an `INGEST_*_ENGINE` setting is
`rust` or `shadow` (R15-03, `backend/app/clients/docproc_client.py`; see
`docs/27_INGESTION_AND_WORKERS_RUNBOOK.md`).

## Layout

| Crate | Path | Role |
|---|---|---|
| `docproc-api` | `crates/api` | axum routing, token check, limits, health, readiness, the `rudix-docproc` binary |
| `docproc-core` | `crates/core` | Pure functions, no I/O: request contract, tokens, tenant scoping, limits, error codes, OCR options, confidence, result and manifest (`ocr/`); PDF page analysis: text blocks, tables, reading order, result and manifest (`extract/`) |
| `docproc-ocr` | `crates/ocr` | PDFium rasterizer, Tesseract recognizer (`leptess`), the bounded page pipeline |
| `docproc-pdf` | `crates/pdf` | PDFium page reader (glyphs, paths, images) and the bounded extraction pipeline |
| `docproc-text` | `crates/text` | Pure text stages: normalization, language detection, DLP (generated patterns), tiktoken tokenizer, six chunking strategies, results and manifests |
| `docproc-storage` | `crates/storage` | Object storage port, S3 client, prefix-scoped store |
| `docproc-telemetry` | `crates/telemetry` | JSON logs and Prometheus metrics |
| `docproc-fuzzing` | `crates/fuzzing` | Fuzz target bodies and hostile seeds (R15-07); runs on stable in `cargo test` |
| `docproc-fuzz` | `fuzz` | cargo-fuzz targets over those bodies; its own workspace (nightly, libFuzzer), never in the image |

`rust-toolchain.toml` pins Rust 1.96.0; `Cargo.lock` is committed; `deny.toml` holds the
licence, advisory, ban, and source policy (`cargo deny`). Build output (`target/`) is ignored.

## Commands

From the repository root:

```bash
make docproc-test    # rustfmt --check, clippy -D warnings, cargo test
make docproc-build   # release build of rudix-docproc
DOCPROC_SHARED_SECRET=$(openssl rand -hex 32) make docproc-run   # against the local SeaweedFS
make up-docproc      # the Compose service (profile docproc)
```

`DOCPROC_JOBS` (default 4) caps parallel compile jobs. Building needs the Tesseract and
Leptonica development files and libclang (`brew install tesseract`, or `apt-get install
libtesseract-dev libleptonica-dev libclang-dev pkg-config tesseract-ocr-eng`). If the build
of `leptonica-sys` fails with `unknown type name 'atomic_int'` (Leptonica >= 1.85 with more than
one clang on the machine), set `BINDGEN_EXTRA_CLANG_ARGS=-D__STDC_NO_ATOMICS__`, as CI and the
image builder do; it makes Leptonica's `l_atomic` a plain `int` for bindgen. The Tesseract
tests skip without the `eng` traineddata unless `DOCPROC_REQUIRE_TESSERACT` is set (CI sets
it); the PDFium test (`crates/ocr/tests/pdfium_parity.rs`) runs only when
`DOCPROC_PDFIUM_LIBRARY` names the library. CI (`ci.yml`, job `docproc`) also runs
`cargo deny --locked check` and `cargo audit --deny warnings`.

Fuzzing (R15-07; needs a nightly toolchain and `cargo install cargo-fuzz`):

```bash
cd services/docproc
cargo run -p docproc-fuzzing --example write_seeds -- fuzz/corpus
cargo +nightly fuzz run text fuzz/corpus/text -- -max_total_time=60
```

Targets: `token`, `request` (job request, every operation's options, stored results read
back for reuse), `text` (staged input, normalize-scan, all six strategies), `pdf_geometry`
(page analysis over arbitrary geometry), and `pdf` (PDFium through the reader and the
rasterizer when `DOCPROC_PDFIUM_LIBRARY` is set; else only the header check). The PDF seeds
include forms nested past `MAX_FORM_DEPTH` and a page with more than `MAX_PAGE_IMAGES` images.
`.github/workflows/docproc-fuzz.yml` runs every target for 60 seconds on each pull request and
push and for 30 minutes nightly, with PDFium installed from the image's pinned release, and
uploads crashing inputs. The `pdf` target runs in fork mode with timeouts and out-of-memory
inputs ignored (`-fork=1 -ignore_timeouts=1 -ignore_ooms=1`; crashes and leaks still stop the
run and fail). Those inputs are deleted, not uploaded, with one warning per kind giving their
count: the worker deadline and memory limit contain them (see "PDFium isolation"). docproc's
own analysis timeouts and OOMs are still caught by the `pdf_geometry` target, which keeps
libFuzzer's defaults. `cargo test` runs the same bodies over the seeds and deterministic
mutations (`DOCPROC_FUZZ_SMOKE_ROUNDS`, default 200 per seed).

## HTTP contract

Internal only: no published port in staging or production; in Kubernetes a ClusterIP Service
and a NetworkPolicy admit only worker pods.

| Method and path | Port | Purpose |
|---|---|---|
| `GET /health` | 8091 | Liveness: `{"status": "ok", "version": ...}` |
| `GET /ready` | 8091 | `200` when object storage answers (HEAD of a probe key); else `503` |
| `POST /v1/extract`, `/v1/ocr`, `/v1/chunk`, `/v1/normalize-scan` | 8091 | Operations |
| `GET /metrics` | 9091 | Prometheus text, on its own listener so scrapers never reach `/v1/*` |

Operation request (`Authorization: Bearer <token>`, JSON body, unknown fields refused):

```json
{
  "request_id": "task-123",
  "organization_id": "<uuid>",
  "document_id": "<uuid>",
  "object_key": "uploads/<organization_id>/<user_id>/<document_id>.pdf",
  "options": {}
}
```

Success is `200 {"request_id", "operation", "manifest"}`. Errors are
`{"error": {"code", "message", "retryable", "field"?, "request_id"?}}` with fixed messages
that never echo request values:

| Code | Status | Retryable | When |
|---|---|---|---|
| `unauthorized` | 401 | no | Missing, malformed, wrongly signed, expired, not-yet-valid, or replayed token |
| `forbidden` | 403 | no | Token for another operation, organization, document, or prefix |
| `invalid_request` | 422 | no | Body does not parse or a field is invalid (`field` names it) |
| `payload_too_large` | 413 | no | Body over `DOCPROC_MAX_REQUEST_BYTES`, object over `DOCPROC_MAX_FILE_BYTES`, or a staged text input over the job memory budget |
| `busy` | 429 | yes | Job queue or nonce cache full; `Retry-After` header |
| `timeout` | 504 | yes | Body read, queue wait, and run together exceeded `DOCPROC_REQUEST_TIMEOUT_MS` |
| `not_implemented` | 501 | no | Operation not in this build: OCR and extract without PDFium |
| `storage_unavailable` | 503 | yes | Object storage unreachable or refusing the credentials |
| `object_not_found` | 404 | no | The object does not exist |
| `internal` | 500 | yes | Anything else, including a panic inside a job |
| `pdf_encrypted` | 422 | no | `/v1/extract`: the PDF needs a password (backend `PDF_ENCRYPTED`) |
| `pdf_malformed` | 422 | no | `/v1/extract`: no `%PDF` header starting at offset 0 to 1024 (checked before PDFium, R15-07) or PDFium cannot open the PDF (the backend retries it with Python). `/v1/extract` and `/v1/ocr`: the PDFium worker process crashed or gave no valid answer (see "PDFium isolation"; nothing is stored, the backend falls back to Python) |

## OCR (`POST /v1/ocr`, R15-04)

Options (all required except `dpi`, `max_pages`, `page_timeout_ms`; unknown options are
refused, errors name the option as `options.<name>`):

| Option | Meaning |
|---|---|
| `pages` | 1-based candidate pages, in the order the backend lists them (at most 10,000 entries) |
| `languages` | Tesseract codes joined with `+` or `,` (`eng+deu`); each must be in `DOCPROC_OCR_LANGUAGES` and installed |
| `dpi` | 72 to 600, default 300 |
| `max_pages` | Pages beyond it are dropped (the smaller of the option and `DOCPROC_MAX_PAGES`) |
| `page_timeout_ms` | Per-page budget (the smaller of the option and `DOCPROC_PAGE_TIMEOUT_MS`) |
| `result_key` | Where the result is written: a `.json` key below `<prefix>/docproc/` |

Pipeline: the PDF is read through the scoped store; one thread renders the pages in request
order with PDFium (grey, at `dpi`); a rayon pool of `DOCPROC_OCR_THREADS` recognizes them with
Tesseract (page segmentation mode 3, one instance per thread and language set). Rendered pages
in flight are bounded by `DOCPROC_MAX_JOB_MEMORY_BYTES` / (`DOCPROC_MAX_PAGE_PIXELS` x 8 bytes),
at least one and at most the pool size.
A page fails with a fixed warning, never an error, when it is beyond the document
(`page_out_of_range`), its raster would exceed `DOCPROC_MAX_PAGE_PIXELS` (`page_too_large`),
rendering or recognition fails or panics (`render_failed`, `recognize_failed`), or it took
longer than its budget (`page_timeout`; Tesseract cannot be interrupted through the safe
bindings, so the budget is checked when the page returns). An unreadable PDF fails every
page (`pdf_open_failed`). When the request stops waiting (timeout), no further page starts
(`cancelled`).

Text and confidence follow the Python path (`ocr_service.py`): Tesseract's blank lines
between paragraphs are dropped (MuPDF's layout), the text is stripped as Python's
`str.strip()`, `confidence` is the Python character-density value (what F299 classifies),
and `tesseract_confidence` is Tesseract's mean word confidence (0 to 1). The document status
(`completed`, `partial`, `failed`, `skipped`) and the averages use the Python rules.

The result object (`application/json`, layout version 1) holds `status`, `languages`, `dpi`,
`duration_ms`, `avg_confidence`, `avg_tesseract_confidence`, `pages` (each with
`page_number`, `status`, `warning`, `confidence`, `tesseract_confidence`, `char_count`,
`duration_ms`, `text`), `source_sha256`, and `options_digest`. A request whose stored result
has the same source SHA-256 and options digest gets it back without running OCR
(`reused: true`). The manifest is the same without `text`, plus `kind: "ocr"`, `result_key`,
`result_sha256`, `result_bytes`, `reused`, and `fingerprint` (the backend's
`ocr_fingerprint`: page counts and `sequence_hash` of page numbers, statuses, and texts).
`crates/core/tests/fixtures/ocr_*_v1.json` pin the layout; the backend parses them
(`backend/tests/test_docproc_ocr_r15_04.py`).

OCR is on when `DOCPROC_PDFIUM_LIBRARY` loads and at least one configured language starts
Tesseract; configured languages without traineddata are logged and refused per request.
Otherwise `/v1/ocr` answers `501` and the backend keeps the Python path. Parity and
throughput: [`docs/roadmap/V1_5_0_OCR_PARITY.md`](../../docs/roadmap/V1_5_0_OCR_PARITY.md).

## PDF extraction (`POST /v1/extract`, R15-05)

Options (all optional except `result_key`; unknown options are refused, errors name the
option as `options.<name>`):

| Option | Meaning |
|---|---|
| `max_pages` | Pages beyond it are not extracted (the smaller of the option and `DOCPROC_MAX_PAGES`); default `DOCPROC_MAX_PAGES` |
| `tables` | Detect tables (default `true`) |
| `images` | Report image blocks (default `true`) |
| `whitespace_tables` | Also emit unruled (whitespace-grid) tables (default `false`; the Python path has none, so they are otherwise only counted) |
| `min_chars_per_page` | Below it a page `requires_ocr` (default 30, at most 100000) |
| `result_key` | Where the result is written: a `.json` key below `<prefix>/docproc/` |

Pipeline: the PDF is read through the scoped store; one thread reads the pages with PDFium
(glyphs in content order with origin, advance, font size and metrics; vector paths; image
boxes), at most twice the pool size of pages at a time, and a rayon pool of
`DOCPROC_EXTRACT_THREADS` analyses them. The analysis reproduces the Python path
(`pdf_engine.py`): text blocks by MuPDF's structured-text rules, ruled tables by a port of
PyMuPDF's `find_tables` (`lines` strategy), blocks mostly covered by a table dropped, image
boxes, `char_count`, text and image coverage, and `requires_ocr`. Each block also gets a
`reading_order` (XY-cut); section text keeps content order, as Python. Whitespace-grid table
candidates are counted per page. A page PDFium cannot read, or whose analysis panics, is
empty with a fixed warning (`page_read_failed`, `analysis_failed`); when the request stops
waiting no further pages are read (`cancelled`). One page is capped at 200,000 glyphs,
200,000 path segments, 10,000 images, and form XObjects nested 16 deep; beyond any cap the
page routes the document to Python (`page_too_complex`).

The result's `route` lists why the backend should extract the document with Python
instead: `table_low_confidence` (a ruled table with missing cells or a character across a
cell border), `table_too_complex` (more than 5,000 path boxes, 4,000 intersections, or 4
million edge pairs), `rotated_page`, `page_too_complex` (a page over the caps),
`form_content` (paths or images inside form XObjects, which the reader does not place), and
`page_limit` (more pages than `DOCPROC_MAX_PAGES` and that below the requested `max_pages`;
such a document is answered without reading any page; raise `DOCPROC_MAX_PAGES`
to the backend's `PDF_EXTRACTION_MAX_PAGES`, 500 by default, or long documents stay on
Python). An encrypted PDF answers `pdf_encrypted`, one PDFium cannot open `pdf_malformed`.

The result object (`application/json`, layout version 1) holds `engine`, `page_count`,
`max_pages`, `duration_ms`, `warnings` (Python wording), `route`, `pages` (each with
`page_number`, `warning`, `width`, `height`, `char_count`, `text_coverage_ratio`,
`image_coverage_ratio`, `requires_ocr`, `text_blocks` with `bbox`, `text`, `reading_order`,
`tables` with `table_index`, `bbox`, `row_count`, `col_count`, `rows`, `markdown`,
`detector`, `detector_confidence`, `images` with `bbox`, `whitespace_candidates`, `route`),
`source_sha256`, and `options_digest`. A request whose stored result has the same source
SHA-256 and options digest gets it back (`reused: true`) unless pages were cancelled. The
manifest is the same without text: per-page statistics and block counts, `totals`, `route`,
`kind: "extract"`, `result_key`, `result_sha256`, `result_bytes`, `reused`, and
`fingerprint` (the backend page sink's: pages, characters, tables, and `sequence_hash` of
page numbers and section texts). `crates/core/tests/fixtures/extract_*_v1.json` pin the
layout; the backend parses them (`backend/tests/test_docproc_extract_r15_05.py`).

Extraction is on when `DOCPROC_PDFIUM_LIBRARY` loads (one binding shared with OCR);
otherwise `/v1/extract` answers `501` and the backend keeps the Python path. If the rayon
analysis pool cannot start, `extract_operation` logs `extract disabled` and extraction is
off the same way (`extract_operation_from`, tested with a failed engine). Parity and
throughput: [`docs/roadmap/V1_5_0_PDF_PARITY.md`](../../docs/roadmap/V1_5_0_PDF_PARITY.md).

## PDFium isolation (`DOCPROC_ISOLATE_PDFIUM`)

A crafted PDF can make a PDFium call run for a very long time, and a PDFium call cannot be
cancelled; a crash inside PDFium would end the whole process. With `DOCPROC_ISOLATE_PDFIUM`
on (the default) the PDFium part of each `/v1/extract` and `/v1/ocr` job (opening, reading,
and rendering the pages; for OCR also recognition) runs in a child process of the same
binary, `rudix-docproc worker` (internal; `crates/api/src/worker`):

- One child per job. The service still reads the PDF from storage, checks idempotency, and
  writes the result; the child gets the job parameters and the PDF bytes on stdin
  (length-prefixed frames, the PDF capped at `DOCPROC_MAX_FILE_BYTES`) and answers with one
  frame on stdout (capped at the smaller of 256 MiB and `DOCPROC_MAX_JOB_MEMORY_BYTES`),
  then exits. Bytes without a `%PDF` header (empty objects included) start no child: the
  in-process path answers them before PDFium, exactly as with isolation off
  (`pdf_malformed` for extraction, every page `pdf_open_failed` for OCR).
- The child starts with a cleared environment holding only the PDFium library path,
  tessdata prefix, thread counts, file-size limit, and log settings (plus `OMP_THREAD_LIMIT`
  and `TESSDATA_PREFIX` when set). It never receives `DOCPROC_SHARED_SECRET*` or the
  storage credentials, never touches storage, and logs to stderr without document bytes,
  keys, or tokens.
- When the request stops waiting (request timeout, client gone) the child is killed. Its job
  slot is held until the child has exited, so `DOCPROC_MAX_CONCURRENT_JOBS` bounds the live
  PDFium processes as well as the jobs.
- A child that dies (signal, non-zero exit) or answers nothing valid fails the request with
  `pdf_malformed` and logs `worker_failed` with the exit status only; the backend falls back
  to the Python path. A child that answered validly but does not exit within 5 seconds is
  killed and its answer used. A child that cannot be started, or cannot set itself up (exit
  status 3: PDFium does not bind, a pool does not start; logged at error level), answers
  `internal`, which the backend retries and its circuit breaker counts, so a broken
  deployment is visible instead of looking like bad documents.
- PDFium has no memory budget of its own, so the service reads the child's resident memory
  every 50 ms (`/proc`, Linux only) and kills it above `DOCPROC_WORKER_MEMORY_BYTES`. The job
  answers `pdf_malformed`, logs `worker_memory_limit`, and falls back like a crash. Memory can
  pass the limit briefly between two readings; the container's own limit is the backstop.
- No parent-death signal is set (it would need a platform call outside the safe code). In
  the image the service is PID 1, so its children end with the container; run elsewhere, a
  child whose parent died ends when its job ends or at its next write to the closed pipe.

Resources: each child builds its own pool of `DOCPROC_EXTRACT_THREADS` (extraction) or
`DOCPROC_OCR_THREADS` (OCR) threads and, for OCR, initialises Tesseract for that job, so the
peak is `DOCPROC_MAX_CONCURRENT_JOBS` x that many threads (plus each child's PDFium thread),
and every job pays PDFium binding and Tesseract start-up (tens of milliseconds, more with
several languages). Size `DOCPROC_MAX_CONCURRENT_JOBS` x threads to the CPUs of the
container (for example 2 jobs x 2 threads on 4 CPUs) and its memory limit to
`DOCPROC_MAX_CONCURRENT_JOBS` x `DOCPROC_WORKER_MEMORY_BYTES` plus the service. With
isolation on, the service's own analysis and recognition pools get one thread each (they
only answer inputs without a PDF header, which return before any analysis); it still binds
PDFium and checks the Tesseract languages at start to decide whether OCR and extraction are
available.

`DOCPROC_ISOLATE_PDFIUM=false` keeps the in-process path (blocking threads, cancellation
between pages or batches only), for development and tests.

## Text operations (`POST /v1/normalize-scan`, `POST /v1/chunk`, R15-06)

Both read page text the worker staged, not the upload: `object_key` must be a `.json` object
below `<prefix>/docproc/`, different from `options.result_key` (otherwise `invalid_request`,
field `object_key`). The worker writes it as
`<prefix>/docproc/<version>/<stage>-<engine>-input.json`:

```json
{"version": 1, "pages": [{"page_number": 1, "text": "..."}]}
```

Unknown fields are refused and at most 100,000 pages are accepted; an input that does not
parse is `invalid_request` with field `object_key`. Unknown options are refused, errors name
the option as `options.<name>`.

`/v1/normalize-scan` options:

| Option | Meaning |
|---|---|
| `language` | Detect the language of the cleaned text (default `true`) |
| `dlp` | Count DLP findings in the cleaned text (default `true`) |
| `result_key` | Where the result is written: a `.json` key below `<prefix>/docproc/` |

It cleans each page as `clean_extracted_sections` does (control characters, whitespace runs,
line rules, the eight cleaning statistics) and, over the non-empty cleaned pages joined with
`\n`, runs the Python language detector and the DLP patterns. The patterns are generated
from `dlp_service._DLP_PATTERNS` (`backend/scripts/docproc_text_parity.py patterns`, file
`crates/text/src/dlp_patterns.json`, embedded at build time); only counts per category are
returned, never matched text. The result holds `pages` (`page_number`, `text`,
`char_count`), `stats`, `language` (`code`, `confidence`), `dlp` (`findings` with
`category` and `count`, `total_findings`, `skipped`), `duration_ms`, `source_sha256`, and
`options_digest`; the manifest has no text: `page_count`, `stats`, `language`, `dlp`,
`kind: "normalize-scan"`, and `fingerprint` (the backend's `clean_fingerprint`).

`/v1/chunk` options (all required):

| Option | Meaning |
|---|---|
| `strategy` | `token_recursive`, `token_fixed`, `paragraph_recursive`, `sentence_window`, `page_aware`, or `heading_aware` (`hierarchical` and `adaptive_hybrid` stay in Python) |
| `chunk_size_tokens` | 1 to 100000 |
| `chunk_overlap_tokens` | Below `chunk_size_tokens` |
| `min_tokens` | At least 1 (the backend sends its profile's value) |
| `encoding` | `cl100k_base`, `o200k_base`, `p50k_base`, `p50k_edit`, or `r50k_base` (the backend resolves it from the embedding model) |
| `result_key` | Where the result is written: a `.json` key below `<prefix>/docproc/` |

The strategies reproduce the Python ones exactly (boundaries, token counts, section paths,
block types; `strategy_version` `1.0`). The result holds `strategy`, `strategy_version`,
`encoding`, `chunks` (`chunk_index`, `page_number`, `text`, `token_count`, `section_path`,
`block_type`), `duration_ms`, `source_sha256`, and `options_digest`; the manifest has
`chunk_count`, `kind: "chunk"`, and `fingerprint` (the backend's `chunk_fingerprint`), no
text. The backend computes `chunk_hash` from the returned text with its own function.

A request whose stored result has the same staged-input SHA-256 and options digest gets it
back (`reused: true`). The options digests start with an output-version tag (`chunk-v1`,
`normalize-scan-v1`, kept in `CHUNK_DIGEST_TAG` and `SCAN_DIGEST_TAG`); a release that changes
chunking, normalization, or language output for the same options bumps the tag, so a retry
after an upgrade recomputes instead of reusing the older result. The staged input size is
bounded by the scoped store's file-size limit, the request timeout, and (R15-07) the job
memory budget: an input whose size times 8 (`TEXT_MEMORY_FACTOR`: parsed pages, normalized
copy, chunks with overlap, token IDs, serialized result) exceeds
`DOCPROC_MAX_JOB_MEMORY_BYTES` is refused with `payload_too_large` before it is parsed, and
the backend runs the stage in Python. With the defaults every input the store accepts fits.
Both run on a blocking thread holding the job slot and need no native library, so they are
always on. Parity and timing:
[`docs/roadmap/V1_5_0_TEXT_PARITY.md`](../../docs/roadmap/V1_5_0_TEXT_PARITY.md).

## Tokens

The backend signs one token per attempt with `DOCPROC_SHARED_SECRET`
(`backend/app/clients/docproc_token.py`, R15-03):

- Format `v1.<payload>.<signature>`: `payload` is the unpadded base64url of the JSON claims,
  `signature` the unpadded base64url of `HMAC-SHA256(secret, "v1." + payload)`.
- Claims: `op` (`extract`, `ocr`, `chunk`, `normalize-scan`), `org`, `doc`, `prefix`, `iat`,
  `exp` (Unix seconds), `nonce` (16 to 128 characters). Unknown claims are refused.
- Checks: signature (constant time) against the current or the previous secret
  (`DOCPROC_SHARED_SECRET_PREVIOUS`, for rotation); `exp - iat` at most
  `DOCPROC_TOKEN_MAX_TTL_SECONDS` (300); `iat` not beyond `DOCPROC_TOKEN_CLOCK_SKEW_SECONDS`
  (30) in the future; not expired.
- Scope: `op` equals the endpoint; `org` and `doc` equal the body; the prefix's second path
  segment is the organization (`uploads/<org>/...`); `object_key` sits under the prefix on a
  `/` boundary, or on a `.` file-extension boundary when the prefix goes below the
  organization folder (`uploads/<org>` never covers `uploads/<org>.pdf`). Jobs get a store that refuses every key outside the prefix, so one
  organization's token can never read another organization's objects.
- `crates/core/tests/fixtures/token_v1.txt` is a known-answer vector computed with Python's
  `hmac`; the Python signer reproduces it (`backend/tests/test_docproc_client_r15_03.py`).
- Request contract used by the backend: `request_id` is `<document>.<version>.<stage>.<engine>`
  and `options.result_key` is `<prefix>/docproc/<version>/<stage>-<engine>.json`, the object
  the operation writes its result to (R15-04 onward), so retries ask for the same result.
  The text operations' `object_key` is the staged input next to it,
  `<prefix>/docproc/<version>/<stage>-<engine>-input.json` (R15-06).
- Single use (R15-07): the first request presenting a valid token spends its nonce, whatever
  happens to that request; presenting it again before `exp` is `401` (rejection reason
  `token_replayed`). Nonces are kept as SHA-256 digests until their token expires, in a
  per-process cache bounded by `DOCPROC_NONCE_CACHE_SIZE`; a full cache answers `429`
  (`nonce_cache_full`) rather than forget a live nonce. The backend signs a fresh nonce per
  attempt, so its retries never trip this. With several replicas a captured token could be
  presented once more to each other replica before it expires (threat model, docs/11).

## Settings

| Variable | Default | Notes |
|---|---|---|
| `DOCPROC_SHARED_SECRET` | required | At least 32 bytes |
| `DOCPROC_SHARED_SECRET_PREVIOUS` | empty | Accepted during rotation |
| `DOCPROC_S3_ENDPOINT` | required | `http://` or `https://` |
| `DOCPROC_S3_BUCKET` | required | The documents bucket |
| `DOCPROC_S3_ACCESS_KEY`, `DOCPROC_S3_SECRET_KEY` | required | The service's own credentials, limited to the bucket |
| `DOCPROC_S3_REGION` | `us-east-1` | |
| `DOCPROC_S3_PATH_STYLE` | `true` | SeaweedFS and MinIO need path style |
| `DOCPROC_S3_TIMEOUT_MS` | `10000` | One storage request |
| `DOCPROC_BIND_ADDR` | `0.0.0.0:8091` | API listener |
| `DOCPROC_METRICS_BIND_ADDR` | `0.0.0.0:9091` | Metrics listener |
| `DOCPROC_LOG_FORMAT` | `json` | `json` or `text` |
| `DOCPROC_LOG_LEVEL` | `info` | `EnvFilter` directive |
| `DOCPROC_TOKEN_MAX_TTL_SECONDS` | `300` | 1 to 3600 |
| `DOCPROC_TOKEN_CLOCK_SKEW_SECONDS` | `30` | At most 300 |
| `DOCPROC_NONCE_CACHE_SIZE` | `100000` | Single-use nonces held (R15-07), 1 to 10,000,000 |
| `DOCPROC_READY_TIMEOUT_MS` | `2000` | `/ready` storage check |
| `DOCPROC_MAX_REQUEST_BYTES` | `65536` | JSON body |
| `DOCPROC_MAX_FILE_BYTES` | `26214400` | Object read limit (25 MiB, the upload limit) |
| `DOCPROC_MAX_CONCURRENT_JOBS` | `2` | Jobs running at once |
| `DOCPROC_MAX_QUEUED_JOBS` | `8` | Waiting jobs; beyond that `429` |
| `DOCPROC_RETRY_AFTER_SECONDS` | `5` | `Retry-After` on `429` |
| `DOCPROC_REQUEST_TIMEOUT_MS` | `300000` | Body read, queue wait, and run |
| `DOCPROC_PAGE_TIMEOUT_MS` | `30000` | Per page; enforced by OCR (R15-04) |
| `DOCPROC_MAX_PAGES` | `100` | Enforced by OCR and extraction (extraction routes longer documents to Python, `page_limit`) |
| `DOCPROC_MAX_PAGE_PIXELS` | `40000000` | Enforced by OCR; at most 2147483647 |
| `DOCPROC_MAX_DECOMPRESSED_BYTES` | `268435456` | Validated (at least `DOCPROC_MAX_FILE_BYTES`) but unused: the service reads no archive format (DOCX stays in Python) and non-PDF bytes never reach PDFium |
| `DOCPROC_MAX_JOB_MEMORY_BYTES` | `1073741824` | OCR: bounds the rendered pages in flight; text: staged input size times 8 (R15-07) |
| `DOCPROC_PDFIUM_LIBRARY` | `/opt/pdfium/lib/libpdfium.so` (image); unset elsewhere | Bound once at start and shared by OCR and extraction; unset or not loadable: both off |
| `DOCPROC_OCR_THREADS` | CPUs available to the process | OCR recognition pool, 1 to 256 |
| `DOCPROC_EXTRACT_THREADS` | CPUs available to the process | PDF page-analysis pool (R15-05), 1 to 256 |
| `DOCPROC_OCR_LANGUAGES` | `eng,deu,spa,fra,ara,fas` | Tesseract codes a request may use (checked against the installed traineddata at start) |
| `DOCPROC_TESSDATA_PREFIX` | Tesseract's default | Traineddata directory |
| `OMP_THREAD_LIMIT` | `1` (image) | Keeps an OpenMP Tesseract build from oversubscribing the page pool |
| `DOCPROC_WORKER_MEMORY_BYTES` | `DOCPROC_MAX_JOB_MEMORY_BYTES`, at least 256 MiB | Resident memory above which a worker process is killed (Linux; at least `268435456`) |
| `DOCPROC_ISOLATE_PDFIUM` | `true` | Run the PDFium part of each OCR and extraction job in a worker process killed at the request deadline (see "PDFium isolation"); `false` runs it in process |

A missing or invalid setting stops the service at start with a message that names the
variable, never its value.

## Logs and metrics

Logs are JSON lines with operation, outcome, duration, error code, and (after validation)
request, organization, and document IDs. They never contain tokens, secrets, object keys,
options, or document bytes; `crates/api/tests/logs.rs` checks this, and
`security_logs.rs` checks it for refused hostile requests (replay, full nonce cache, memory
budget, staged archive). Rejection reasons (`rudix_docproc_rejections_total{reason}`):
`token_missing`, `token_malformed`, `token_bad_signature`, `token_expired`,
`token_not_yet_valid`, `token_bad_lifetime`, `token_bad_nonce`, `token_replayed`,
`nonce_cache_full`, `too_large`, `body_timeout`, `invalid`, `scope`, `busy`.

Metrics: `rudix_docproc_requests_total{operation,outcome}`,
`rudix_docproc_request_duration_seconds{operation}`, `rudix_docproc_jobs_in_flight`,
`rudix_docproc_jobs_queued`, `rudix_docproc_rejections_total{reason}`,
`rudix_docproc_build_info{version}`, and for OCR `rudix_docproc_ocr_pages_total{outcome}`,
`rudix_docproc_ocr_page_duration_seconds`, `rudix_docproc_ocr_reused_total`, and for PDF
extraction `rudix_docproc_extract_pages_total{outcome}`,
`rudix_docproc_extract_tables_total{detector}`, `rudix_docproc_extract_routes_total{reason}`,
`rudix_docproc_extract_reused_total`, and for the text operations
`rudix_docproc_text_jobs_total{operation,outcome}` (`computed`, `reused`),
`rudix_docproc_chunks_total{strategy}`, and `rudix_docproc_dlp_findings_total{category}`,
and for PDFium isolation `rudix_docproc_worker_exits_total{outcome}` (`ok`, `killed`: the
request stopped waiting while the child ran, `memory_limit`, `crashed`, `setup_failed`,
`spawn_failed`).
The text job logs (`chunk finished`, `normalize-scan finished`) carry IDs, counts, and the
duration only. The OCR job log (`ocr finished`) carries IDs, page
counts, and the duration; the extraction log (`extract finished`) IDs, page and table counts,
whether the document is routed, and the duration. `crates/api/tests/ocr_logs.rs` and
`extract_logs.rs` check they never carry text or keys.

## Image

`Dockerfile`: a Rust builder (pinned digest; Tesseract, Leptonica, and libclang for
`leptess`), a stage that downloads a pinned PDFium release from `bblanchon/pdfium-binaries`
and checks its SHA-256 per architecture, and a Debian runtime with Tesseract and the same
traineddata as the worker image (`eng`, `ara`, `fas`, `deu`, `spa`, `fra`) and
`OMP_THREAD_LIMIT=1`.
The runtime runs as UID 10001, needs no writable root filesystem, and its health check is
`rudix-docproc healthcheck` (no curl in the image). PDFium is not installed on developer
machines; tests that need it skip when the library is absent.
