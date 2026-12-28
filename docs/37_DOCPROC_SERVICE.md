# 37 - Document-processing service (docproc)

Status: implemented in 1.5.0 (`R15-02` to `R15-08`), off by default. With every
`INGEST_*_ENGINE` setting on `python` (the default) the backend behaves as in 1.0.0 and never
calls the service. Plan: [roadmap/V1_5_0_IMPLEMENTATION_PLAN.md](./roadmap/V1_5_0_IMPLEMENTATION_PLAN.md).
Service reference (settings, error table, token format, metrics):
[`services/docproc/README.md`](../services/docproc/README.md).

## Purpose

`docproc` (`services/docproc`, binary `rudix-docproc`) takes the CPU-bound ingestion stages out
of the Python workers: OCR, PDF extraction, chunking, and text cleaning (normalization,
language detection, DLP counting). It is one stateless Rust service that speaks HTTP/JSON
(axum). The Python path stays the default, the reference for parity, and the fallback.

## Architecture

```mermaid
flowchart LR
    W[Ingest worker] -- "POST /v1/* + HMAC token" --> D[docproc]
    D -- "scoped credentials" --> M[(MinIO documents bucket)]
    D -- "result object + manifest" --> W
    W --> PG[(PostgreSQL)]
    W --> Q[(Qdrant)]
```

- The worker signs one short-lived token per attempt (`app/clients/docproc_token.py`) and
  calls the service through `app/clients/docproc_client.py` (httpx, retries, circuit breaker).
- The service reads the document from object storage with its own credentials, runs the
  operation, writes the result next to the document under `<prefix>/docproc/<version>/`, and
  answers with a small manifest. Document text never travels in the HTTP response.
- Crates: `docproc-api` (routing, token check, limits), `docproc-core` (pure functions),
  `docproc-ocr` (PDFium rasterizer, Tesseract), `docproc-pdf` (PDFium page reader),
  `docproc-text` (normalization, DLP, tokenizer, six chunking strategies), plus storage and
  telemetry crates.
- Libraries: PDFium (`pdfium-render`, bound at run time from `DOCPROC_PDFIUM_LIBRARY`),
  Tesseract (`leptess`), `tiktoken-rs`, `regex`, an S3 client, `prometheus`, `tracing`.
  Without PDFium, OCR and extraction answer `501 not_implemented` and the backend falls back
  to Python; the text operations do not need it.
- PDFium isolation (`DOCPROC_ISOLATE_PDFIUM`, default `true`): the PDFium part of each OCR
  and extraction job runs in a child process of the same binary (`rudix-docproc worker`),
  one per job, with a cleared environment (no shared secret, no storage credentials). The
  service kills the child when the request stops waiting and holds the job slot until it has
  exited, so a slow or crashing PDFium call ends that job only. It also kills a child whose
  memory passes `DOCPROC_WORKER_MEMORY_BYTES` (default 1 GiB). A crashed child answers
  `pdf_malformed` (Python fallback); a child that cannot start or set itself up answers the
  retryable `internal`. Bytes without a PDF header start no child. Each child builds its own
  pool (`DOCPROC_EXTRACT_THREADS` or `DOCPROC_OCR_THREADS`) and starts Tesseract per OCR job,
  so peak threads are `DOCPROC_MAX_CONCURRENT_JOBS` x that pool size: size both to the
  container's CPUs. No parent-death signal is set; in the image the service is PID 1, so its
  children end with it. Details: "PDFium isolation" in the service README.

## API

Internal only: no published port in staging or production. Operations take
`Authorization: Bearer <token>` and a JSON body (`request_id`, `organization_id`,
`document_id`, `object_key`, `options`).

| Endpoint | Port | Stage |
|---|---|---|
| `POST /v1/ocr` | 8091 | OCR of the candidate pages |
| `POST /v1/extract` | 8091 | PDF text blocks, tables, reading order |
| `POST /v1/normalize-scan` | 8091 | Cleaning, language detection, DLP counting |
| `POST /v1/chunk` | 8091 | Tokenizing and the six chunking strategies |
| `GET /health`, `GET /ready` | 8091 | Liveness; readiness (object storage answers) |
| `GET /metrics` | 9091 | Prometheus, on a separate listener |

Errors use `{"error": {"code", "message", "retryable", "field"?, "request_id"?}}` with fixed
messages that never echo request values. The code table is in the service README.

## Security model

- Tokens are HMAC-SHA256, scoped to one operation, organization, document, and object
  prefix, valid for at most `DOCPROC_TOKEN_MAX_TTL_SECONDS` (default 300 s, range 1 to 3600), and single use (replay is `401`).
- The prefix's second segment must be the organization, and every object key a job touches
  is checked against it, so one tenant's token never reads another tenant's objects.
- Limits: request body, file size, pages, page pixels, job memory, concurrent and queued
  jobs (`429` with `Retry-After`), per-page and per-request timeouts, panic isolation.
- PDFium runs in a killable worker process per job (`DOCPROC_ISOLATE_PDFIUM`): a crafted PDF
  can make a PDFium call run for a very long time, which the request deadline now ends, and
  a PDFium crash no longer stops the service.
- No document text, object keys, tokens, or secrets in logs or error bodies.
- Container: non-root, no published port, with `networkPolicy.egress.enabled` in Helm, egress only to DNS and object storage.
- Details and test references: "docproc threat model" in
  [11_SECURITY_AND_PRODUCTION_CHECKLIST.md](./11_SECURITY_AND_PRODUCTION_CHECKLIST.md).

## Limits and settings

All service limits are `DOCPROC_*` variables with defaults and ranges in the service README
(for example `DOCPROC_MAX_FILE_BYTES`, `DOCPROC_MAX_PAGES`, `DOCPROC_MAX_CONCURRENT_JOBS`,
`DOCPROC_MAX_QUEUED_JOBS`, `DOCPROC_REQUEST_TIMEOUT_MS`, `DOCPROC_ISOLATE_PDFIUM`). Backend-side settings
(`INGEST_OCR_ENGINE`, `INGEST_PDF_ENGINE`, `INGEST_CHUNK_ENGINE`, `INGEST_CLEAN_ENGINE`,
`DOCPROC_URL`, call budget, retries, breaker) are in `.env.example` and in
[27_INGESTION_AND_WORKERS_RUNBOOK.md](./27_INGESTION_AND_WORKERS_RUNBOOK.md).

## Operations

- Engines per stage: `python` (default), `shadow` (Python is the result; docproc output is
  compared by fingerprint), `rust` (service result, Python fallback on any failure). Stopping
  the service never fails a document.
- Rollout order, gates read from Prometheus, and rollback:
  [roadmap/V1_5_0_ROLLOUT.md](./roadmap/V1_5_0_ROLLOUT.md) and
  `backend/scripts/docproc_rollout_gate.py`.
- Deploy: Compose profile `docproc` ([10_DEPLOYMENT_DOCKER.md](./10_DEPLOYMENT_DOCKER.md)),
  Helm `docproc:` values block with optional KEDA autoscaling
  ([28_KUBERNETES_HELM_DEPLOYMENT.md](./28_KUBERNETES_HELM_DEPLOYMENT.md)).
- Signals and troubleshooting (replayed tokens, fallback reasons, nonce cache):
  [27_INGESTION_AND_WORKERS_RUNBOOK.md](./27_INGESTION_AND_WORKERS_RUNBOOK.md).
- CI: job `docproc` (rustfmt, clippy, tests, `cargo deny`, `cargo audit`), the fuzz workflow,
  and the signed image ([14_GITHUB_ACTIONS_CI_CD_PIPELINE.md](./14_GITHUB_ACTIONS_CI_CD_PIPELINE.md)).
- Local: `make docproc-test`, `make docproc-build`, `make docproc-run`, `make up-docproc`.

## Parity method

The Python implementation is the reference. The synthetic, licence-clean corpus under
`backend/tests/fixtures/docproc_corpus/` has golden outputs of the Python path.

- Chunks, token counts, hashes, and DLP findings must match exactly
  ([roadmap/V1_5_0_TEXT_PARITY.md](./roadmap/V1_5_0_TEXT_PARITY.md)).
- OCR and PDF extraction are held to thresholds, with the differences listed
  ([roadmap/V1_5_0_OCR_PARITY.md](./roadmap/V1_5_0_OCR_PARITY.md),
  [roadmap/V1_5_0_PDF_PARITY.md](./roadmap/V1_5_0_PDF_PARITY.md)). Low-confidence tables are
  routed back to the Python path.
- The reference is the Python path with `OCR_RECOGNIZER=pymupdf`, `OCR_READ_PICTURES=false`,
  and `PDF_EXTRACTION_ALIGNED_TABLES=false`. The service does not have the layout, reading order,
  right-to-left, table, chart, and line place features of the default Python path yet
  ([03_RAG_WORKFLOW.md](./03_RAG_WORKFLOW.md), "OCR, tables, and charts").
- The baseline and the local after-state are in
  [roadmap/V1_5_0_INGEST_BASELINE.md](./roadmap/V1_5_0_INGEST_BASELINE.md). Staging soak
  results and PDFium timings are procedures that have not been run; no number stands in for
  them.
- In production, `shadow` mode compares the same fingerprints on live documents and reports
  `rudix_docproc_shadow_total` and `rudix_docproc_shadow_diff_fields_total`.

## Rust toolchain for contributors

The toolchain is pinned in `services/docproc/rust-toolchain.toml` (1.96.0, with clippy and
rustfmt); `Cargo.lock` is committed and `target/` is ignored. Building needs the Tesseract and
Leptonica development files and libclang. PDFium is optional locally: its tests skip when
`DOCPROC_PDFIUM_LIBRARY` is unset. Pure-logic tests always run.
