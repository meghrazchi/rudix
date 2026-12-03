# rudix-docproc

The Rust document-processing service (v1.5.0). It takes the CPU-bound parts of ingestion
(OCR, PDF extraction, then chunking and cleaning) out of the Python workers. Plan and
architecture: [`docs/roadmap/V1_5_0_IMPLEMENTATION_PLAN.md`](../../docs/roadmap/V1_5_0_IMPLEMENTATION_PLAN.md).

Status: the service skeleton (R15-02) and OCR (R15-04). Every endpoint authenticates,
validates, scopes, and limits a request; `/v1/ocr` runs OCR (see "OCR" below), the other
operations answer `501 not_implemented` until R15-05 (PDF extraction) and R15-06 (chunking,
normalization, DLP). The Python path stays the
default and the fallback: workers call the service only when an `INGEST_*_ENGINE` setting is
`rust` or `shadow` (R15-03, `backend/app/clients/docproc_client.py`; see
`docs/27_INGESTION_AND_WORKERS_RUNBOOK.md`).

## Layout

| Crate | Path | Role |
|---|---|---|
| `docproc-api` | `crates/api` | axum routing, token check, limits, health, readiness, the `rudix-docproc` binary |
| `docproc-core` | `crates/core` | Pure functions, no I/O: request contract, tokens, tenant scoping, limits, error codes, OCR options, confidence, result and manifest (`ocr/`) |
| `docproc-ocr` | `crates/ocr` | PDFium rasterizer, Tesseract recognizer (`leptess`), the bounded page pipeline |
| `docproc-storage` | `crates/storage` | Object storage port, S3/MinIO client, prefix-scoped store |
| `docproc-telemetry` | `crates/telemetry` | JSON logs and Prometheus metrics |

`rust-toolchain.toml` pins Rust 1.96.0; `Cargo.lock` is committed; `deny.toml` holds the
licence, advisory, ban, and source policy (`cargo deny`). Build output (`target/`) is ignored.

## Commands

From the repository root:

```bash
make docproc-test    # rustfmt --check, clippy -D warnings, cargo test
make docproc-build   # release build of rudix-docproc
DOCPROC_SHARED_SECRET=$(openssl rand -hex 32) make docproc-run   # against the local MinIO
make up-docproc      # the Compose service (profile docproc)
```

`DOCPROC_JOBS` (default 4) caps parallel compile jobs. Building needs the Tesseract and
Leptonica development files and libclang (`brew install tesseract`, or `apt-get install
libtesseract-dev libleptonica-dev libclang-dev pkg-config tesseract-ocr-eng`). The Tesseract
tests skip without the `eng` traineddata unless `DOCPROC_REQUIRE_TESSERACT` is set (CI sets
it); the PDFium test (`crates/ocr/tests/pdfium_parity.rs`) runs only when
`DOCPROC_PDFIUM_LIBRARY` names the library. CI (`ci.yml`, job `docproc`) also runs
`cargo deny --locked check` and `cargo audit --deny warnings`.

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
| `unauthorized` | 401 | no | Missing, malformed, wrongly signed, expired, or not-yet-valid token |
| `forbidden` | 403 | no | Token for another operation, organization, document, or prefix |
| `invalid_request` | 422 | no | Body does not parse or a field is invalid (`field` names it) |
| `payload_too_large` | 413 | no | Body over `DOCPROC_MAX_REQUEST_BYTES`, or object over `DOCPROC_MAX_FILE_BYTES` |
| `busy` | 429 | yes | Job queue full; `Retry-After` header |
| `timeout` | 504 | yes | Body read, queue wait, and run together exceeded `DOCPROC_REQUEST_TIMEOUT_MS` |
| `not_implemented` | 501 | no | Operation not in this build (chunk, normalize-scan), or OCR and extract without PDFium |
| `storage_unavailable` | 503 | yes | Object storage unreachable or refusing the credentials |
| `object_not_found` | 404 | no | The object does not exist |
| `internal` | 500 | yes | Anything else, including a panic inside a job |
| `pdf_encrypted` | 422 | no | `/v1/extract`: the PDF needs a password (backend `PDF_ENCRYPTED`) |
| `pdf_malformed` | 422 | no | `/v1/extract`: PDFium cannot open the PDF (the backend retries it with Python) |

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
- Single-use nonces (replay protection) are added in R15-07.

## Settings

| Variable | Default | Notes |
|---|---|---|
| `DOCPROC_SHARED_SECRET` | required | At least 32 bytes |
| `DOCPROC_SHARED_SECRET_PREVIOUS` | empty | Accepted during rotation |
| `DOCPROC_S3_ENDPOINT` | required | `http://` or `https://` |
| `DOCPROC_S3_BUCKET` | required | The documents bucket |
| `DOCPROC_S3_ACCESS_KEY`, `DOCPROC_S3_SECRET_KEY` | required | The service's own credentials, limited to the bucket |
| `DOCPROC_S3_REGION` | `us-east-1` | |
| `DOCPROC_S3_PATH_STYLE` | `true` | MinIO needs path style |
| `DOCPROC_S3_TIMEOUT_MS` | `10000` | One storage request |
| `DOCPROC_BIND_ADDR` | `0.0.0.0:8091` | API listener |
| `DOCPROC_METRICS_BIND_ADDR` | `0.0.0.0:9091` | Metrics listener |
| `DOCPROC_LOG_FORMAT` | `json` | `json` or `text` |
| `DOCPROC_LOG_LEVEL` | `info` | `EnvFilter` directive |
| `DOCPROC_TOKEN_MAX_TTL_SECONDS` | `300` | 1 to 3600 |
| `DOCPROC_TOKEN_CLOCK_SKEW_SECONDS` | `30` | At most 300 |
| `DOCPROC_READY_TIMEOUT_MS` | `2000` | `/ready` storage check |
| `DOCPROC_MAX_REQUEST_BYTES` | `65536` | JSON body |
| `DOCPROC_MAX_FILE_BYTES` | `26214400` | Object read limit (25 MiB, the upload limit) |
| `DOCPROC_MAX_CONCURRENT_JOBS` | `2` | Jobs running at once |
| `DOCPROC_MAX_QUEUED_JOBS` | `8` | Waiting jobs; beyond that `429` |
| `DOCPROC_RETRY_AFTER_SECONDS` | `5` | `Retry-After` on `429` |
| `DOCPROC_REQUEST_TIMEOUT_MS` | `300000` | Body read, queue wait, and run |
| `DOCPROC_PAGE_TIMEOUT_MS` | `30000` | Per page; enforced by OCR (R15-04) |
| `DOCPROC_MAX_PAGES` | `100` | Enforced by OCR |
| `DOCPROC_MAX_PAGE_PIXELS` | `40000000` | Enforced by OCR; at most 2147483647 |
| `DOCPROC_MAX_DECOMPRESSED_BYTES` | `268435456` | Zip bombs; enforced by the operations |
| `DOCPROC_MAX_JOB_MEMORY_BYTES` | `1073741824` | OCR: bounds the rendered pages in flight |
| `DOCPROC_PDFIUM_LIBRARY` | `/opt/pdfium/lib/libpdfium.so` (image); unset elsewhere | Bound at start (R15-04); unset or not loadable: OCR off |
| `DOCPROC_OCR_THREADS` | CPUs available to the process | OCR recognition pool, 1 to 256 |
| `DOCPROC_OCR_LANGUAGES` | `eng,deu,spa,fra,ara,fas` | Tesseract codes a request may use (checked against the installed traineddata at start) |
| `DOCPROC_TESSDATA_PREFIX` | Tesseract's default | Traineddata directory |
| `OMP_THREAD_LIMIT` | `1` (image) | Keeps an OpenMP Tesseract build from oversubscribing the page pool |

A missing or invalid setting stops the service at start with a message that names the
variable, never its value.

## Logs and metrics

Logs are JSON lines with operation, outcome, duration, error code, and (after validation)
request, organization, and document IDs. They never contain tokens, secrets, object keys,
options, or document bytes; `crates/api/tests/logs.rs` checks this.

Metrics: `rudix_docproc_requests_total{operation,outcome}`,
`rudix_docproc_request_duration_seconds{operation}`, `rudix_docproc_jobs_in_flight`,
`rudix_docproc_jobs_queued`, `rudix_docproc_rejections_total{reason}`,
`rudix_docproc_build_info{version}`, and for OCR `rudix_docproc_ocr_pages_total{outcome}`,
`rudix_docproc_ocr_page_duration_seconds`, `rudix_docproc_ocr_reused_total`. The OCR job log
(`ocr finished`) carries IDs, page counts, and the duration; `crates/api/tests/ocr_logs.rs`
checks it never carries page text or keys.

## Image

`Dockerfile`: a Rust builder (pinned digest; Tesseract, Leptonica, and libclang for
`leptess`), a stage that downloads a pinned PDFium release from `bblanchon/pdfium-binaries`
and checks its SHA-256 per architecture, and a Debian runtime with Tesseract and the same
traineddata as the worker image (`eng`, `ara`, `fas`, `deu`, `spa`, `fra`) and
`OMP_THREAD_LIMIT=1`.
The runtime runs as UID 10001, needs no writable root filesystem, and its health check is
`rudix-docproc healthcheck` (no curl in the image). PDFium is not installed on developer
machines; tests that need it skip when the library is absent.
