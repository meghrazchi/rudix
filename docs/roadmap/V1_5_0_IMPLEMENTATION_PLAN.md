# v1.5.0 — Rust Document-Processing Service: Implementation Plan

## Metadata

- `Owner`: Rudix maintainers
- `Status`: Planned (needs owner approval: new language, new service, new container)
- `Last Updated`: 2026-12-02
- `Baseline`: `develop` at `852dcb93`
- `Related Docs`: [V1_X_ROADMAP_OVERVIEW.md](./V1_X_ROADMAP_OVERVIEW.md),
  [../27_INGESTION_AND_WORKERS_RUNBOOK.md](../27_INGESTION_AND_WORKERS_RUNBOOK.md),
  [../10_DEPLOYMENT_DOCKER.md](../10_DEPLOYMENT_DOCKER.md),
  [../28_KUBERNETES_HELM_DEPLOYMENT.md](../28_KUBERNETES_HELM_DEPLOYMENT.md),
  [../11_SECURITY_AND_PRODUCTION_CHECKLIST.md](../11_SECURITY_AND_PRODUCTION_CHECKLIST.md)

## 1. Purpose

Move the CPU-bound parts of document processing out of the Python workers into one Rust
service, so documents index faster and the workers stop blocking on CPU work. Each stage
moves only after its output matches the Python implementation on a fixed corpus, and each
keeps the Python path as a fallback.

## 2. What is CPU-bound today

| # | Work | Where | Note |
|---|---|---|---|
| 1 | OCR | `backend/app/domains/documents/services/ocr_service.py` | Tesseract through PyMuPDF, one page at a time, 300 dpi, up to 100 pages |
| 2 | PDF text, layout, tables | `backend/app/domains/documents/extraction/pdf_engine.py` | `get_text("dict")` and `find_tables` per page |
| 3 | Chunking and tokenization | `backend/app/domains/documents/chunking/strategies/` | tiktoken across 8 strategies |
| 4 | DOCX and TXT extraction | `backend/app/domains/documents/services/text_extraction.py` | Whole file in memory |
| 5 | Normalization | `backend/app/domains/documents/services/text_normalization.py` | Per-character loop plus regex |
| 6 | DLP scan | `backend/app/domains/documents/services/dlp_service.py` | Regex over the full text |
| 7 | Language detection | `backend/app/domains/documents/services/language_detection_service.py` | Heuristic, four languages |
| 8 | Hashing | `upload_validation.py`, `chunking/hashing.py` | SHA-256 of uploads and chunks |

All of it runs synchronously inside the worker's async loop, one document per process
(`ingest` pool, prefork, concurrency 2).

Not candidates (already outside Python): embeddings and rerank (provider calls), keyword
search (Postgres), malware scanning (clamd), graph extraction (model calls and Neo4j I/O).

## 3. Decisions taken (recommended; see overview section 5)

| Decision | Option taken | Why | Fallback |
|---|---|---|---|
| D7 Scope | One service, `rudix-docproc`; OCR and PDF first | Two largest costs; one deployable to operate | OCR only |
| D8 Transport | HTTP/JSON (axum); documents passed by object-storage reference, results written back to object storage | No new protocol tooling; large payloads stay out of request bodies | gRPC later if profiling shows JSON overhead |
| In-process vs service | Service | Crash and memory isolation from workers, independent scaling, no native wheel in the backend image | A PyO3 extension for hashing and tokenization only, if a network hop is too slow for small calls |
| PDF engine | PDFium bindings (`pdfium-render`) | Permissive licence; layout and text extraction | MuPDF bindings: AGPL, already the licence position of PyMuPDF; needs an explicit owner decision |
| OCR engine | Tesseract through `leptess`, same traineddata and language mapping as today | Output parity with the current engine | — |
| Tokenizer | `tiktoken-rs` with the same encodings | Token-exact parity with Python tiktoken | — |

## 4. Architecture

```
ingest worker (Python)                         rudix-docproc (Rust)
  stage: extract ──POST /v1/extract──────────▶ fetch object (MinIO, scoped credentials)
  stage: ocr     ──POST /v1/ocr──────────────▶ page pool (rayon), per-page timeout
  stage: chunk   ──POST /v1/chunk────────────▶ tokenizer + strategies
  stage: clean   ──POST /v1/normalize-scan───▶ normalize + language + DLP in one pass
        ◀── result manifest (JSON) + result object key ──
```

- The service is stateless and internal only: no published port, reachable on the compose
  network or through a ClusterIP Service and a NetworkPolicy that admits only worker pods.
- Requests carry `organization_id`, `document_id`, `request_id`, an object key, and options.
  Authentication is a short-lived HMAC token signed by the backend
  (`DOCPROC_SHARED_SECRET`), scoped to one object key and one operation.
- The service reads and writes only under the object prefix in the token, with its own
  MinIO credentials limited to the documents bucket.
- Limits enforced in the service: maximum file size, pages, page pixels, decompressed size
  (zip bombs), per-page and per-request timeouts, memory cap per job, concurrency cap with a
  bounded queue (`429` with `Retry-After` when full).
- No document text in logs; logs carry IDs, sizes, durations, and error codes. Metrics on
  `/metrics` (Prometheus), health on `/health` and `/ready`.
- Untrusted input: parsing runs in a worker thread pool with `catch_unwind`, and the
  container runs as non-root, read-only root filesystem, no network egress except object
  storage.

## 5. Work packages

Merge order: R15-01 → R15-02 → R15-03 → R15-04 → R15-05 → R15-06 → R15-07 → R15-08 → R15-09.

### R15-01 — Baseline and parity corpus

- Fix the measurement first: move CPU work off the event loop in Python
  (`asyncio.to_thread` around OCR, extraction, chunking, DLP) so heartbeats and timeouts
  behave; this is a small standalone win and makes the baseline honest.
- Corpus under `backend/tests/fixtures/docproc_corpus/` (synthetic and licence-clean):
  text PDFs, scanned PDFs in the four supported languages, tables, multi-column layouts,
  large PDFs, DOCX with tables and links, TXT in several encodings, malformed and hostile
  files.
- Script `backend/scripts/ingest_stage_benchmark.py`: per-stage wall time, CPU time, peak
  memory, pages per second, written to `docs/roadmap/V1_5_0_INGEST_BASELINE.md`.
- Golden outputs of the Python implementation for the corpus (text, blocks, tables, chunks,
  token counts, hashes, DLP findings, language).
- Status: implemented (`docs/roadmap/V1_5_0_INGEST_BASELINE.md`, `backend/tests/fixtures/docproc_corpus/`, `backend/scripts/ingest_stage_benchmark.py`). Result: OCR and PDF extraction are about 98% of the CPU-bound time; the other stages are each under 0.5%, so R15-06 may be optional, pending an owner decision after the R15-05 parity and latency results.
- Exit: a recorded baseline; the stage ranking in section 2 confirmed or corrected. If OCR
  and PDF are not the dominant costs, the scope of R15-04 to R15-06 changes before any Rust
  is written.

### R15-02 — Service skeleton

- `services/docproc/` (Cargo workspace): `crates/api` (axum, routing, auth, limits),
  `crates/core` (pure functions, no I/O), `crates/storage` (S3 client), `crates/telemetry`.
- `rust-toolchain.toml` pinned; `cargo deny` (licences, advisories), `cargo audit`,
  `clippy -D warnings`, `rustfmt` in CI; `Cargo.lock` committed.
- Multi-stage `Dockerfile` (builder, then a slim runtime with Tesseract traineddata and
  PDFium), non-root, health check.
- Compose: service `docproc` in `docker-compose.yml` (profile `docproc`) and in the staging
  and production files (no host ports; `check_compose_config.sh` already fails on any
  published port other than the edge).
- Helm: `deploy/helm/rudix/templates/docproc/{deployment,service,pdb}.yaml` and a
  NetworkPolicy, values block `docproc:` (disabled by default), following the `mcp` templates.
- CI: job `docproc` (build, test, lint, deny, audit), image built, scanned, and signed in the
  release workflow like the other images.
- Makefile targets: `make docproc-build`, `make docproc-test`, `make docproc-run`.
- Status: implemented (`services/docproc/`, `services/docproc/README.md`). Every `/v1/*`
  endpoint authenticates (HMAC token, contract in the README), validates, scopes to the
  organization prefix, and limits (bounded queue, `429` with `Retry-After`, request timeout,
  panic isolation), then answers `501 not_implemented` until R15-04 to R15-06 add the
  operations. Deviations from the text above: `/metrics` is served on a separate port (9091)
  so the NetworkPolicy can open it to monitoring without exposing `/v1/*`; Compose uses the
  `RUDIX_DOCPROC_IMAGE` variable, and the release workflow builds, signs, and scans the image
  but the staging and production deploy steps do not pass it yet (R15-08 rollout); the
  service's bucket-limited MinIO user is created by the operator (documented in
  `docs/10_DEPLOYMENT_DOCKER.md`), not by `minio-init`; per-job memory, page, pixel, and
  decompression limits are carried to the operations, which enforce them from R15-04;
  single-use nonces stay with R15-07.

### R15-03 — Python client and stage switch

- `backend/app/clients/docproc_client.py`: async HTTP client from the central client factory,
  timeouts, retries with backoff on `429` and `5xx`, circuit breaker, token signing.
- Settings in `backend/app/core/settings/workers.py`: `DOCPROC_URL`, `DOCPROC_SHARED_SECRET`,
  and one engine switch per stage: `INGEST_OCR_ENGINE`, `INGEST_PDF_ENGINE`,
  `INGEST_CHUNK_ENGINE`, `INGEST_CLEAN_ENGINE`, each `python` (default), `rust`, or `shadow`.
- `shadow` runs Python as the source of truth, calls Rust in parallel, and records
  differences (counts and hashes, never text) to a metric and the pipeline run record.
- Automatic fallback: a Rust failure or timeout runs the Python path for that stage, counted
  in `rudix_docproc_fallback_total{stage,reason}`.
- Worker jobs stay idempotent: results are keyed by document, version, stage, and engine.
- Tests: client, token, fallback, shadow diff recording, retry idempotency.
- Status: implemented (`backend/app/clients/docproc_client.py`, `docproc_token.py`,
  `create_docproc_client` in `app/clients/factory.py`, `app/workers/ingestion/engines.py`,
  `app/core/metrics_docproc.py`; runbook section in `docs/27_INGESTION_AND_WORKERS_RUNBOOK.md`).
  Deviations: a manifest format does not exist until R15-04 to R15-06, so each stage's
  `RustCall` has no converter or manifest fingerprint yet; `rust` falls back
  (`not_implemented` while the service answers `501`, else `unsupported`) and `shadow`
  records the same reasons. Those packages add the converter (for PDF, one that writes pages
  through the extract sink) and the manifest fingerprint. Chunking and cleaning read their
  input from PostgreSQL stage artifacts, which the service cannot read, so they fall back
  with `unsupported` without a call until R15-06 stages that input in object storage. The
  clean switch covers normalization only; language and DLP join it in R15-06. "Version" in
  the job key is the document's F253 `current_version_id` (`base` when none). Results are
  keyed through `request_id` and an `options.result_key`, which the operations must honour.
  Engine outcomes are recorded as pipeline events (node `docproc`), not a new column, so no
  migration is needed.

### R15-04 — OCR

- `/v1/ocr`: rasterize pages (PDFium), OCR pages in parallel (rayon, pool size from CPU
  quota), per-page timeout, language packs from the existing ISO-to-Tesseract mapping
  (F232), per-page confidence from Tesseract's own word confidences alongside the existing
  character-density heuristic (kept for parity of `OcrQualityStatus`, F299).
- Result: per-page text, confidence, duration; written to object storage; manifest returned.
- Parity: character error rate against the Python goldens below a threshold per language;
  identical page ordering and page numbers.
- Expected gain comes mainly from page parallelism; the baseline decides whether DPI or
  preprocessing (deskew, binarize) also changes.
- Prerequisite carried from R15-02: the docproc runtime image ships only the `eng`, `ara`,
  and `fas` traineddata (copied from the worker image), but the R15-01 corpus has scanned
  PDFs in en, de, es, and fr (`deu`, `spa`, `fra` in `ocr_language_config.py`). Add
  `tesseract-ocr-deu`, `-spa`, and `-fra` to `services/docproc/Dockerfile` (and to the worker
  image if the Python goldens assume them) before measuring de/es/fr parity, or state which
  languages the parity check covers.
- Status: implemented (`services/docproc/crates/ocr/`, `crates/core/src/ocr/`,
  `crates/api/src/ocr.rs`; backend `app/workers/ingestion/docproc_ocr.py`; results in
  [V1_5_0_OCR_PARITY.md](./V1_5_0_OCR_PARITY.md)). Both images now ship `deu`, `spa`, and
  `fra`. Parity on the corpus (recognition measured locally on PyMuPDF-rendered pages): 18
  of 19 pages identical to the goldens, worst normalized CER 0.002 (spa), no
  `OcrQualityStatus` change; a 12-page scan goes from 3.9 pages/s (one thread, the Python
  rate) to 13.9 pages/s on four threads. Deviations: PDFium is not installed locally, so
  rasterization parity runs in `crates/ocr/tests/pdfium_parity.rs` where
  `DOCPROC_PDFIUM_LIBRARY` is set (procedure in the parity document; not yet recorded).
  The per-page timeout is checked when the page returns: Tesseract offers no safe
  cancellation through `leptess`, and an interruptible monitor needs `unsafe` FFI, which the
  workspace forbids (follow-up for R15-07); the request timeout bounds the job and stops
  further pages. Tesseract's blank paragraph lines are dropped to match MuPDF's layout (the
  only text-layout difference found). The memory cap is enforced by bounding rendered pages
  in flight (8 bytes per raster pixel budgeted), not by measuring allocation. Without PDFium
  the service still starts and `/v1/ocr` answers `501`, so the backend keeps falling back.
  DPI and preprocessing stay at the Python settings: the baseline shows no reason to change
  them.

### R15-05 — PDF extraction

- `/v1/extract` for PDF: text blocks with coordinates, reading order, page classification
  inputs (text density, image area) for `pdf_classifier.py`, table detection.
- Tables are the parity risk: PyMuPDF's `find_tables` has no drop-in equivalent. Plan:
  implement ruled-line and whitespace-grid detection; documents where the Rust detector's
  confidence is low are routed to the Python table path (per document, recorded), so table
  quality never drops silently.
- Encrypted and malformed PDFs return typed errors that map to the existing ingestion error
  codes.
- Parity: block text equality after normalization, page count, table cell agreement rate on
  the corpus, and downstream check that chunk counts and citation page numbers match.
- Status: implemented (`services/docproc/crates/core/src/extract/`, `crates/pdf/`,
  `crates/api/src/extract.rs`; backend `app/workers/ingestion/docproc_extract.py`; results
  in [V1_5_0_PDF_PARITY.md](./V1_5_0_PDF_PARITY.md)). Parity on the corpus (analysis
  measured locally on PyMuPDF geometry): page count equal on 15 of 15 PDFs, 873 of 873
  blocks and 237 of 237 pages equal after normalization, the 2 corpus tables identical (cell
  agreement 1.000), and downstream `page_aware` and `token_recursive` chunks identical in
  count, citation page numbers, and hashes; the analysis runs at about 107,000 pages/s on one
  thread. Deviations: the table path is a port of PyMuPDF's own `find_tables` rather than a
  new ruled-line detector, so ruled tables match cell for cell; whitespace-grid detection
  exists but is only counted unless a request sets `whitespace_tables`, because the Python
  path has no unruled tables and emitting them would change text and chunks. Routing is per
  document on more reasons than table confidence (`table_too_complex`, `rotated_page`,
  `page_too_complex`, `form_content`, `page_limit`), recorded as the fallback reason. A
  malformed PDF (`pdf_malformed`) falls back to Python, which repairs more files, instead of
  failing directly; an encrypted one fails with `PDF_ENCRYPTED` without running Python. The
  document profile is classified in the worker with `pdf_classifier.py` from the page
  inputs. `reading_order` is an additional block field; section text keeps the Python
  content order. Only the advanced extraction path is reproduced. PDFium is bound once per
  process and shared with OCR. PDFium reader parity, end-to-end latency, and the Linux
  throughput table are recorded procedures (`crates/pdf/tests/pdfium_parity.rs` where
  `DOCPROC_PDFIUM_LIBRARY` is set). With the default `DOCPROC_MAX_PAGES` (100) documents
  over 100 pages route to Python (`page_limit`) until it is raised to
  `PDF_EXTRACTION_MAX_PAGES`.

### R15-06 — Chunking, tokenization, normalization, DLP, language, hashing

- `/v1/chunk`: `token_recursive`, `token_fixed`, `paragraph_recursive`, `sentence_window`,
  `page_aware`, `heading_aware` first; `hierarchical` and `adaptive_hybrid` stay in Python
  until the others pass parity (they compose the simpler ones).
- Parity is exact: same chunk boundaries, token counts, and `chunk_hash` values, because
  `chunk_hash` drives embedding reuse; a mismatch would force re-embedding.
- `/v1/normalize-scan`: normalization, language detection, and DLP in a single pass over the
  text (Rust `regex` set; the patterns are generated from the Python definitions by a build
  step so the two cannot drift). DLP findings must match exactly on the corpus.
- Hashing: streamed SHA-256 on upload stays in Python (`hashlib` is already native code);
  not moved.
- DOCX and TXT extraction: move only if R15-01 shows a real cost.
- Status: implemented.
  - Rust: `services/docproc/crates/text/`, `crates/api/src/text.rs`.
  - Backend: `app/workers/ingestion/docproc_text.py`, with the clean, dlp and chunk stages
    switched over.
  - Generator and benchmark: `backend/scripts/docproc_text_parity.py`.
  - Results: [V1_5_0_TEXT_PARITY.md](./V1_5_0_TEXT_PARITY.md).
- Parity is exact on 30 cases (6 edge cases and the 24 small corpus files):
  - 63 of 63 cleaned pages, all statistics, 30 of 30 language results, and every DLP count
    (28 findings);
  - 2,942 of 2,942 chunks over 396 strategy runs (index, page, token count, text hash,
    section path, block type).
- Local CPU timing on the corpus cases, median of 10 runs: 0.95 to 1.07 ms in Rust against
  7.45 to 7.86 ms in Python for normalize, language and DLP; 5.91 to 6.42 ms against 13.28 to
  14.05 ms for the six strategies.
- Deviations:
  - `chunk_hash` is computed by the worker from the returned text, not by the service. The
    function is the same, so equal text gives an equal hash.
  - Cleaning and chunking read stage artifacts, so each job first stages its pages as
    `<prefix>/docproc/<version>/<stage>-<engine>-input.json`. The engine switch gained a
    `prepare` step for this. A staging failure falls back with `stage_input_failed`, and
    text that cannot be encoded falls back with `unsupported`.
  - On docproc, language and DLP come from the clean stage's single pass. The dlp stage
    applies its policy to those counts and does not scan again.
  - Shadow fingerprints for clean now include the statistics, language and DLP hashes.
  - The IBAN pattern's Unicode `\b` can differ from Python's next to combining marks, some
    connector punctuation and No-category digits. No measured case is affected.
  - Upload hashing and DOCX/TXT extraction stay in Python, as the plan allows.
  - The staging soak is a recorded procedure, not a result.
  - The `/v1/chunk` and `/v1/normalize-scan` options digests carry an output-version tag
    (`chunk-v1`, `normalize-scan-v1`), like the OCR and extract digests; bump it when the
    output changes so a stored result from an older release is never reused.
  - Follow-up for R15-07: the text operations do not apply the job's memory limits. The
    staged input is bounded only by the scoped store's file-size limit, the request
    timeout, and the job slot. The threat model and the fuzzing of the staged-input parser
    and chunkers should cover a maximum-size input.

### R15-07 — Security review

- Threat model in `docs/11_SECURITY_AND_PRODUCTION_CHECKLIST.md`: hostile files, resource
  exhaustion, token replay (single-use nonce, short expiry), tenant isolation (prefix-scoped
  token), supply chain (`cargo deny`, pinned base image digest, image signing).
- Fuzzing: `cargo fuzz` targets for the PDF, DOCX, and text entry points, run in CI for a
  bounded time and nightly for longer.
- Tests: oversized file, zip bomb, timeout, cross-organization object key refused, expired
  and replayed token refused, no text in logs.
- Carried from R15-04 (decided, to record in the threat model): pool threads reuse one
  Tesseract instance across pages and organizations; adaptive learning and matching and the
  document dictionary are switched off at creation so no recognition state crosses tenants
  (tested in `crates/ocr/src/tesseract_tests.rs`, see `V1_5_0_OCR_PARITY.md`).
- Carried from R15-05: the PDFium reader caps one page at 200,000 glyphs, 200,000 path
  segments, 10,000 images, and form XObjects nested 16 deep (`page_too_complex`); include
  deep form nesting and image-heavy pages in the PDF fuzz targets and the threat model.
- Follow-up carried from R15-02: with `networkPolicy.egress` enabled, docproc gets the
  release-wide egress (DNS, all release pods, `extraRules` such as model providers); give it
  its own egress policy limited to object storage and DNS.
- Status: implemented. Threat model, decisions, and accepted risk in
  `docs/11_SECURITY_AND_PRODUCTION_CHECKLIST.md` ("docproc threat model").
  - Replay: tokens are single use (`crates/api/src/replay.rs`). The first request with a
    valid token spends its nonce; a second one before `exp` is `401` (`token_replayed`).
    The per-process cache holds SHA-256 digests until expiry and is bounded
    (`DOCPROC_NONCE_CACHE_SIZE`, 100,000); when full it answers `429` instead of forgetting
    a live nonce.
  - Hostile files: bytes without a `%PDF` header starting at offset 0 to 1024 never reach PDFium
    (`crates/core/src/sniff.rs`, PDFium's own rule, so parity is unchanged). Text jobs now
    apply the job memory budget (staged input size times 8; `payload_too_large`, the
    backend falls back), closing the R15-06 follow-up.
  - Fuzzing: `crates/fuzzing` (target bodies, hostile seeds, a stable smoke run in
    `cargo test`) and `fuzz/` (cargo-fuzz targets `token`, `request`, `text`,
    `pdf_geometry`, `pdf`). `.github/workflows/docproc-fuzz.yml` runs each for 60 s on pull
    requests and pushes and 30 min nightly, with PDFium from the image's pinned release; the
    PDF seeds include forms nested past `MAX_FORM_DEPTH` and a page past `MAX_PAGE_IMAGES`,
    and `crates/fuzzing/tests/pdfium_seeds.rs` checks they route `page_too_complex`.
  - Tests: `crates/api/tests/security.rs` (oversized object on every operation, zip bomb,
    timeout, cross-organization object key, expired and replayed token, nonce cache full,
    memory budget and maximum-size input) and `security_logs.rs` (no text, token, nonce, or
    key in the logs of refused requests).
  - Egress: with `networkPolicy.egress.enabled` the release-wide policy leaves docproc out;
    `docproc-egress` allows DNS, `networkPolicy.dataStores` of kind `objects`, and
    `docproc.networkPolicy.egressRules`. The render fails when neither names object storage.
  - Carried decisions recorded: the Tesseract instance reuse with adaptive learning,
    matching, and the document dictionary off; the PDFium reader caps; `unsafe` stays
    forbidden, so Tesseract is still not interrupted mid-page (accepted, bounded by the
    pixel cap, the request timeout, and the job slot).
- Deviations:
  - DOCX has no Rust entry point (DOCX and TXT extraction stayed in Python in R15-06), so
    there is no DOCX cargo-fuzz target. `backend/tests/test_docx_mutation_r15_07.py`
    mutates the DOCX corpus against the Python extractor instead (byte flips, damaged and
    missing parts, external entities that must not resolve, entity expansion that must be
    refused); no new Python dependency.
  - The zip-bomb test checks that no operation inflates an archive (a ZIP fails the header
    check or is not a staged JSON input). The service has no archive reader, so
    `DOCPROC_MAX_DECOMPRESSED_BYTES` stays validated but unused; compressed streams inside
    a PDF are inflated by PDFium and bounded only by the page caps, the container memory
    limit, and the job concurrency (accepted risk in the threat model).
  - Nonces are remembered per process, not shared between replicas (a shared store would
    be a new dependency): a captured token could be presented once more to each other
    replica before it expires (accepted risk in the threat model).
  - cargo-fuzz needs a nightly toolchain, which is not installed locally: the fuzz crate was
    type-checked on stable (`cargo check` in `fuzz/`), and the bodies ran on stable through
    the smoke tests (20,000 mutations per seed in release mode, no failure). No
    coverage-guided run or PDFium run happened locally; the first ones are the CI runs.
  - Open finding, not suppressed: `cargo audit --deny warnings` fails on RUSTSEC-2026-0543
    (`chrono` unmaintained), pulled in by `pdfium-render` since R15-04. It needs an owner
    decision (an ignore with a review date, or a `pdfium-render` release without `chrono`).

### R15-08 — Rollout

- `shadow` on staging for every stage; differences reviewed; gates: parity thresholds met,
  fallback rate below a threshold, no increase in ingestion failures.
- Switch stages to `rust` one at a time (OCR, then PDF, then chunking, then clean), each
  through a staging soak, then production per environment setting.
- Re-run `ingest_stage_benchmark.py`; record before and after in
  `docs/roadmap/V1_5_0_INGEST_BASELINE.md`.
- Worker pool sizing revisited (the `ingest` pool becomes mostly I/O-bound, so concurrency
  can rise); KEDA trigger for `docproc` on queue depth and CPU.
- Follow-up carried from R15-02: when the docproc profile is on,
  `deploy/scripts/check_deploy_env.sh` must require a pinned `RUDIX_DOCPROC_IMAGE` (the
  staging and production compose files fall back to `registry.invalid/rudix/docproc:unset`,
  so a missing value only shows up as a pull failure).
- Status: implemented as far as it can be without staging, Docker, or PDFium (procedure,
  gates, and results in [V1_5_0_ROLLOUT.md](./V1_5_0_ROLLOUT.md) and the after-state in
  [V1_5_0_INGEST_BASELINE.md](./V1_5_0_INGEST_BASELINE.md)).
  - Gates: `app/workers/ingestion/docproc_rollout.py` (pure decisions) and
    `backend/scripts/docproc_rollout_gate.py` (reads Prometheus; reports, never switches).
    The new `rudix_docproc_rust_total{stage}` counter is the denominator of the rust fallback
    rate. Mismatch limits per stage are starting values for the owner to review.
  - Deploy: the release workflow deploys, verifies, and promotes the docproc digest like
    api and worker (Terraform `docproc_image`), `check_deploy_env.sh` requires a pinned
    `RUDIX_DOCPROC_IMAGE` when the `docproc` profile is on (the follow-up from R15-02), and
    `rollback.sh` restores the tag's docproc image.
  - Autoscaling: a `rudix-docproc` ScaledObject (queued jobs per replica and CPU) and a
    docproc ServiceMonitor in the chart. The `ingest` pool concurrency default stays 2; no
    higher value was measured, the sizing method is in the rollout document.
  - After-state, local: OCR recognition 13.9 pages/s on four threads against 4.0 on one
    (3.5x) for a 12-page scan, 2.0x on the whole corpus; text work 7.2 and 12.5 ms in Python
    against 1.0 and 5.9 ms in Rust. The PDF figure is analysis only (PDFium is not
    installed), so the 2x target for extraction is unmeasured end to end.
  - Not done, as procedures: the staging shadow and rust soaks, the production switches, the
    production-side before/after, and the PDFium-dependent measurements.
- Deviations: `ingest_stage_benchmark.py` only times the Python stages, so its `after` block
  is a control run (noise) and the Rust numbers come from the parity programs. The
  `ocr_parity` example was broken by the R15-07 header check and is fixed.

### R15-09 — Documentation

- New `docs/37_DOCPROC_SERVICE.md` (architecture, API, limits, operations, parity method);
  update `docs/README.md`, `docs/01_ARCHITECTURE_OVERVIEW.md`,
  `docs/27_INGESTION_AND_WORKERS_RUNBOOK.md`, `docs/10_DEPLOYMENT_DOCKER.md`,
  `docs/28_KUBERNETES_HELM_DEPLOYMENT.md`, `docs/14_GITHUB_ACTIONS_CI_CD_PIPELINE.md`,
  `docs/08_SERVICE_IMPLEMENTATION_GUIDE.md` (Rust toolchain), `.env.example`, `AGENTS.md` (Rust standards and
  commands), `docs/CHANGELOG.md`.
- Status: implemented (`docs/37_DOCPROC_SERVICE.md`). Docs 10, 14, 27, 28, and `.env.example` were
  updated by their own packages (R15-02 to R15-08) and are unchanged here; this package added
  doc 37, the index entry, the architecture and implementation-guide sections, the `AGENTS.md`
  Rust standards, and the changelog line.

## 6. Exit criteria

- A recorded baseline and after-state on the same corpus and hardware.
- Target: OCR throughput scales with cores (at least 3x on 4 cores), PDF extraction at least
  2x. Targets until measured.
- Parity: exact for chunks, tokens, hashes, DLP; thresholds met for OCR and extraction.
- With every engine switch on `python`, behaviour matches `1.0.0`.
- Fallback works: stopping `docproc` does not fail any document.
- CI builds, tests, lints, audits, scans, and signs the image.

## 7. Risks

| Risk | Mitigation |
|---|---|
| Output differences change chunks and force re-embedding | Exact parity gates; engine recorded per document; no silent switch for existing documents |
| Table extraction quality drops | Confidence-based routing to the Python table path |
| A second toolchain raises maintenance cost | One service, small API, pure `core` crate with property tests; CI covers it end to end |
| Library licences (PDF engines) | `cargo deny` licence policy; PDFium chosen; MuPDF needs an explicit decision |
| The network hop costs more than it saves on small documents | Size threshold: small text documents stay on the Python path |
| The baseline shows a different bottleneck (for example embeddings) | R15-01 gates the scope before Rust work starts |
