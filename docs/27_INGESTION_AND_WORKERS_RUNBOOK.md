# Ingestion and Workers Runbook

## Metadata

- `Owner`: Rudix maintainers
- `Status`: Review
- `Last Updated`: 2026-11-27
- `Related Docs`: [03_RAG_WORKFLOW.md](./03_RAG_WORKFLOW.md),
  [11_SECURITY_AND_PRODUCTION_CHECKLIST.md](./11_SECURITY_AND_PRODUCTION_CHECKLIST.md),
  [12_EVALUATION_AND_MONITORING.md](./12_EVALUATION_AND_MONITORING.md),
  [06_DATABASE_SCHEMA.md](./06_DATABASE_SCHEMA.md),
  [roadmap/V0_6_0_IMPLEMENTATION_PLAN.md](./roadmap/V0_6_0_IMPLEMENTATION_PLAN.md)

## 1. Purpose

How document ingestion runs on the Celery workers in `0.6.0`, and what an operator does when
a run stalls, fails, or is dispatched twice. Later `0.6.0` work packages append their own
section here.

## 2. Scope

In scope: the staged ingestion chain (R06-01), run identity and resume, the reaper, the
transactional outbox for request-path dispatch, failed stage retries, and tenant binding of
Celery tasks; worker pools, time limits, and dead-letter queues (C1, section "Worker
platform"). Out of scope: vector index generations (A2), agent runs (C2), connector sync (D1).

## 3. Assumptions and Constraints

- RabbitMQ with `task_acks_late` and `task_reject_on_worker_lost`: a message whose worker dies
  is delivered again with the same task id and kwargs.
- One dev `worker` consumes every queue in `task_queues`; staging and production run the
  five C1 pools (`worker-ingest`, `-graph`, `-sync`, `-eval`, `-default`).
- `INGEST_PIPELINE_MODE=inline` is kept for one milestone and then removed.

## 4. Design or Procedure

### Stages and queues

`INGEST_PIPELINE_MODE=chain` (default) runs each stage as its own task:

| Task | Queue setting (default) |
|---|---|
| `documents.ingest.extract`, `.clean_detect`, `.dlp`, `.chunk` | `CELERY_QUEUE_DOCUMENTS_PROCESSING` (`documents.processing`) |
| `documents.ingest.embed`, `.index`, `.finalize` | `CELERY_QUEUE_DOCUMENTS_EMBEDDING` (`documents.processing`) |
| `documents.graph_extract` | `CELERY_QUEUE_DOCUMENTS_GRAPH` (`documents.graph`) |
| `documents.graph_relations`, `documents.graph_relations_sync`, `documents.graph_relations_repair` (beat, 1.4.0) | `CELERY_QUEUE_DOCUMENTS_GRAPH` (`documents.graph`) |

`documents.process` (and `documents.reindex`) claim the document exactly as before, choose the
run, and dispatch the first stage that is not completed. Each stage task:

1. checks the document belongs to its `organization_id` kwarg (else `tenant_mismatch`);
2. returns `superseded` when `documents.processing_task_id` is no longer its `claim_token`;
3. on a completed stage row, dispatches the next stage again (idempotent) and returns;
4. leases its row in `document_processing_stages` with its own message id (a live lease of
   another message returns `lease_held`), runs, marks the row completed, and publishes the
   next stage **before** it returns, so the broker keeps the message until the hand-off is out.

With `INGEST_FAST_LANE=true` (default) step 4 usually continues with the next stage in the same
task instead of publishing it (see "Ingestion throughput").

`finalize` is the only writer of `indexed` and of the embedding usage event; its task then
writes the completion audit and notification once, and dispatches `documents.graph_extract`.
`INGEST_PIPELINE_MODE=inline` runs the same stages in the claiming task.

### Resume and reaper

- A fresh claim starts a run whose id is derived from the document and the claiming task id,
  so a redelivered `documents.process` reaches the same run, not a second chain.
- A redelivered stage message continues its stage (completed embed batches are skipped).
- Each stage start, and every `INGEST_HEARTBEAT_EVERY_PARTS` artifact parts or embed batches,
  refreshes `documents.processing_started_at` while the run holds the claim.
- `documents.reap_stale` releases documents silent for `DOCUMENT_PROCESSING_STALE_SECONDS` and
  re-queues `documents.process` with `resume_run_id` = the latest unfinished run, so the run
  continues after its last completed stage (extraction and OCR are not redone). A stage row
  still `running` is taken over once its heartbeat is older than `INGEST_STAGE_LEASE_SECONDS`.
- `documents.stage_artifacts.purge` (daily, 04:05 UTC) deletes artifacts older than
  `INGEST_STAGE_ARTIFACT_TTL_HOURS` (72) of documents that are not processing.

### Outbox

Upload, delete, retry-delete, reindex, graph reindex, and OCR retry write their task as an
`outbox_messages` row in the transaction of the document change, then publish it right after
commit. When the broker is down the response is unchanged (`deferred` or `503`) and the row
stays `pending`; `outbox.relay` (every `OUTBOX_RELAY_INTERVAL_SECONDS`, batches of
`OUTBOX_RELAY_BATCH_SIZE`, `FOR UPDATE SKIP LOCKED`) publishes it with backoff and marks it
`failed` after `OUTBOX_MAX_ATTEMPTS`. The relay claims its batch in a short transaction
(attempts counted, `available_at` moved forward by a 300-second claim lease), publishes with
no transaction open, then records the outcomes in a second short transaction, so a slow or
unreachable broker never holds row locks that a request or another relay would wait on; a
relay that dies mid-batch releases its rows after the lease. A reindex whose publication
failed restores the previous status and cancels its row (`last_error = cancelled`). Publishing a row twice is harmless:
the second `documents.process` finds the claim held and skips.

```sql
-- Pending and failed dispatches by task.
SELECT task_name, status, count(*), min(created_at)
FROM outbox_messages WHERE status <> 'published' GROUP BY 1, 2;
```

### Failed stage retry

A stage task that fails for good records a `FailedJob` with `task_name = documents.process`
(`documents.reindex` for reindex runs) and `metadata = {"stage", "run_id"}`. The failed-job
dashboard retry sends `documents.process` with `job_id`; the task reads the run id from the job
and resumes that run at the failed stage. Retryable failures keep their artifacts for that
retry (the purge removes them after the TTL); permanent ones (DLP block, validation) drop them.
A `documents.graph_extract` infrastructure failure records `documents.graph_reindex`.

### Tenant binding

`RudixTask.__call__` binds `tenant_context_scope(organization_id)` for the task, and
`on_failure` binds it again for the `FailedJob` write and the terminal-failure hook, so strict
row-level security applies to worker writes. Document tasks and stage tasks compare the
document's organisation with the kwarg before any write and raise `tenant_mismatch` (no
`FailedJob`, no status change; counted in `rudix_worker_tenant_mismatch_total`). A
`documents.process` message without `organization_id` (published before `0.6.0`) resolves it
with one `maintenance_session()` read. Beat tasks use `maintenance_session()`.

### Vector writes and memory

R06-02, R06-06, R06-07.

**Temporary files.** The `extract` stage streams the stored object to a temporary file in
`INGEST_TEMP_DIR` (unset: the system temporary directory) with reads of
`INGEST_DOWNLOAD_CHUNK_BYTES` (1 MiB) and removes it when the stage ends, also on failure.
Size the directory for the largest accepted upload (`MAX_UPLOAD_SIZE_MB`) times the number of
ingestion tasks that run at once on the host (worker concurrency of the processing queue), plus
headroom; use local disk, not a network mount. A full disk fails the stage as transient
`SOURCE_OBJECT_READ_FAILED` (log `Ingestion temporary file write failed`). Leftover
`rudix-ingest-*` files after a hard kill (SIGKILL, OOM) can be deleted when no worker runs.

**Memory.** PDF pages are extracted one at a time from the file and written to the stage
artifacts as they are produced; TXT is decoded in `INGEST_TEXT_SEGMENT_CHARS` sections. Text
blocks are read through `get_text("dict")` because PyMuPDF 1.28's `get_text("blocks")` keeps
the objects it returns alive (`tests/test_ingestion_memory_bounds.py` checks both the bound
and that the blocks are identical). `INGEST_MEMORY_CEILING_MB` (512) is the documented design
bound for one extract run; it is not enforced. `clean_detect`, `dlp`, and `chunk` still hold
the text of every page, and DOCX is still loaded whole, so the upload limit stays the bound for
those.

**Reuse and cleanup.** `embed` reuses stored vectors by `(organization_id, embedding_model,
chunk_hash)` and marks every point with `ingest_run_id`; `index` deletes the document's points of
other runs and requires the point count to match the embeddable chunks. A
`QDRANT_POINT_COUNT_MISMATCH` failure is transient: the retry resumes at `index`; if it
persists, check for concurrent writers of the same document or a partially applied delete,
then reindex the document. Reuse needs the `chunk_hash` payload index, which
`python -m app.clients.qdrant_bootstrap` adds to an existing collection.

**Qdrant clients and bootstrap.** Writes use `AsyncQdrantClient` with
`QDRANT_WRITE_TIMEOUT_SECONDS` (30), chat retrieval one with `QDRANT_SEARCH_TIMEOUT_SECONDS`
(unset: `QDRANT_TIMEOUT_SECONDS`, 2 s). `ensure_qdrant_collection()` runs at API startup, at
worker process start (both gated by `QDRANT_BOOTSTRAP_COLLECTION`), and in the deploy step
`python -m app.clients.qdrant_bootstrap` (`make migrate-qdrant`), not on the write path. A write
that gets 404 for the configured collection bootstraps it once and retries
(`qdrant.collection.missing_on_write`).

**Settings to evaluate on staging before changing.** Every tuning setting defaults to unset
(the server default) and applies only when a collection is created; an existing collection
only logs `qdrant.collection.tuning_differs`. Change them only after the accuracy gate
(`make eval-smoke`, the nightly suite, `docs/12`) passes on a staging collection built with the
new values, and compare recall and latency there:

| Setting | What to evaluate |
|---|---|
| `QDRANT_HNSW_M`, `QDRANT_HNSW_EF_CONSTRUCT` | Graph density and build effort; recall against index size and build time. |
| `QDRANT_HNSW_M=0` with `QDRANT_HNSW_PAYLOAD_M` (e.g. 16) | Tenant-partitioned HNSW from Qdrant's multitenancy guide: per-tenant graphs on the `organization_id` tenant index instead of one global graph. Every Rudix search filters by organisation; measure recall for small and large tenants. |
| `QDRANT_SCALAR_QUANTIZATION`, `QDRANT_QUANTIZATION_QUANTILE`, `QDRANT_QUANTIZATION_ALWAYS_RAM` | int8 vectors (about 4x less vector memory); recall loss and rescoring cost. |
| `QDRANT_VECTORS_ON_DISK`, `QDRANT_HNSW_ON_DISK`, `QDRANT_ON_DISK_PAYLOAD` | RAM against latency. qdrant-client 1.20 marks the `on_disk` flags deprecated in favour of `memory`; the server image is not pinned (`qdrant/qdrant:latest`), so check them against the deployed server version. |
| `QDRANT_SHARD_NUMBER`, `QDRANT_REPLICATION_FACTOR` | Only for a Qdrant cluster; a single node keeps 1. |
| `QDRANT_STORE_PARENT_TEXT=false` | Smaller payloads; chat retrieval then reads parent text from `document_chunks` in one query per search. Measure retrieval latency first. Points written while it is false have no parent text: setting it back to true needs a reindex of those documents. Evaluation and safety scoring use the payload only. |

Applying a new value to an existing deployment means building a new collection (reindex)
with it; 0.6.0 package A2 adds index generations for that.

### CPU work runs off the event loop (1.5.0, R15-01)

OCR, page extraction (PDF, DOCX, TXT), text cleaning and language detection, the DLP scan,
and chunking are synchronous CPU work. The stage code runs each of them in a worker thread
(`app/workers/ingestion/offload.py`: `run_cpu`, `run_cpu_coroutine`, `iterate_cpu`) so the
worker's event loop is no longer blocked while a document is processed. A Celery soft
time limit that fires during offloaded work is delivered by cancelling the running task
(`run_async`), so the stage is marked failed (`TASK_INTERRUPTED`), its cleanup runs, and no
task carries over to the next one. A thread cannot be interrupted, so the call in flight
(one Tesseract or PyMuPDF page, or a whole chunking run) keeps using CPU until it returns,
and may overlap with the next task on that worker; per-page granularity bounds this. The
stage cleanup waits for that call before closing the document or the page iterator.
Results, artifacts, and metrics are unchanged. No setting controls it: a task still processes
one document, and the threads run one call at a time. OCR through PyMuPDF holds the GIL for
one page at a time, so a short stall per page remains when OCR runs in the task process
(one page, `INGEST_PAGE_WORKERS=1`, or a CPU budget of 1); page workers avoid it. The per-stage cost
baseline and the parity corpus for that move are in
[roadmap/V1_5_0_INGEST_BASELINE.md](./roadmap/V1_5_0_INGEST_BASELINE.md) and
`backend/tests/fixtures/docproc_corpus/README.md`.

### Ingestion throughput

Measurements, decisions, and rejected options are in
[roadmap/INGESTION_THROUGHPUT_PLAN.md](./roadmap/INGESTION_THROUGHPUT_PLAN.md). None of these
settings changes extracted text, chunks, or vectors, except a page time limit, which is off by
default; each one can be turned off alone.

**Page workers** (`app/workers/ingestion/page_workers/`). The Python OCR engine spreads the
candidate pages of a document over child processes, and the Python PDF engine does so from
`INGEST_PDF_PARALLEL_MIN_PAGES` pages on, in batches of `INGEST_PDF_BATCH_PAGES`.

- A task uses at most `INGEST_PAGE_WORKERS` processes. All ingestion tasks of one container
  share `INGEST_CPU_BUDGET` slots (lock files in `INGEST_TEMP_DIR`, freed by the kernel when a
  process dies). A task never waits for a slot to make progress: its first process always
  runs, and the others return their slot after every batch. Unset, the budget is the CPU limit
  of the container, reduced to what its memory limit holds at `INGEST_MEMORY_CEILING_MB` per
  process after the same amount for each process of the worker's pool (its real size, also
  when the worker was started without a pool name and has one process per CPU). With the default
  limits (2 CPUs, 4 GiB, concurrency 2) that is 2: raise the CPU limit to gain more.
- A small memory limit turns page workers off: with 2 GiB and concurrency 4 the budget is 1, so
  pages are processed one at a time in the task process. The size of a process is checked only
  after each page, so a dense large page can exceed `INGEST_MEMORY_CEILING_MB`: two processes on
  A2 pages used 1,197 MB together. Leave headroom when documents have large, dense scans.
- A task that has used an extra process for one second gives its slot to a waiting task, so a
  second large document gets its share of the budget within a few seconds.
- A child gets a minimal environment without credentials, reads page numbers from a pipe, and
  ends when the pipe closes. On Linux the kernel also kills it together with the process that
  started it, even inside native code. Elsewhere an orphan can finish its batch, and a hung one
  ends after the longest task time limit. Worker containers run an init process (`init: true`
  in Compose, `workers.shareProcessNamespace` in the chart) that reaps ended orphans.
- A child that crashes is replaced and its pages run again one by one. A page that ends its
  process runs once more alone in a new one; if that ends too, the stage fails with
  `PAGE_WORKER_LOST` and the normal retries apply. A crash never stores an empty page.
- There is no time limit per page: the stage's task limit bounds a slow page, as before page
  workers existed. `INGEST_OCR_PAGE_TIMEOUT_SECONDS` and `INGEST_PDF_PAGE_TIMEOUT_SECONDS` set
  one (seconds for one page, not for a batch). A page over it is stored as a failed page
  WITHOUT text, with a warning in the snapshot, and the document is still indexed: use it only
  when an incomplete document is better than a failed one. `OCR_PAGE_TIMEOUT_SECONDS` applies to
  the docproc engine only.
- With the Tesseract program (`OCR_RECOGNIZER`) each page process starts one `tesseract`
  process at a time, about 60 to 100 MB beside the page process. When a page time limit ends the
  page process, the `tesseract` process it started still finishes its one image.
- Pages beyond `OCR_MAX_PAGES` are not recognized. The OCR quality snapshot of the document
  has a warning with their number.
- To go back to the engine and tables of before: `OCR_RECOGNIZER=pymupdf`,
  `OCR_READ_PICTURES=false`, and `PDF_EXTRACTION_ALIGNED_TABLES=false`.
- A child whose peak memory passed `INGEST_MEMORY_CEILING_MB` is replaced after its batch.
  Only the child's own memory counts (`VmHWM` on Linux), not that of the worker that started it.
- A cancelled or time-limited stage kills its children at once.
- When no child can start, the pages run in the task process, one at a time.
- Off: `INGEST_PAGE_WORKERS=1`. The `rust` engines do not use page workers.

**Local copies.** The extract stage works on a private copy of the stored file
(`rudix-ingest-*` in `INGEST_TEMP_DIR`) and removes it at the end. A worker killed with SIGKILL
leaves the copy behind. Every worker start removes copies that belong to the same user, are
older than the longest task time limit, and are not locked by a running task (log
`ingestion.stale_copies_removed`, counts only).

**Fast lane.** With `INGEST_FAST_LANE=true` the message that finished a stage runs the next
one in the same task. Stage rows, leases, artifacts, the DLP scan before any vector is
written, and the claim checks are the same; a redelivered message skips the completed stages
and resumes the one it was running. The next stage is published as its own message when it is
a graph stage, when it routes to another queue (a separate `CELERY_QUEUE_DOCUMENTS_EMBEDDING`), when
its engine is not `python`, when `embed` has more than `INGEST_FAST_LANE_MAX_CHUNKS` chunks
to embed (the large document goes to the back of the queue), or when the task used half of its
soft time limit. The retries of one message (`CELERY_TASK_MAX_RETRIES`) then cover all
stages it runs. `FailedJob.metadata.stage` names the stage that failed.

**Embedding requests.** One worker process sends at most `EMBEDDING_MAX_CONCURRENT_BATCHES`
requests at a time. A rate limit halves that number, down to 1; a run of successful requests
as long as the current limit raises it by one. The provider sees at most worker processes
times this setting; there is no limit across processes and no per-organization share.

**Rows.** The chunk stage writes pages and chunks in batches of 500 rows per round trip.

| Signal | Meaning and action |
|---|---|
| `RudixPageWorkersUnavailable`, log `ingestion.page_workers_unavailable` | Children cannot start (process limit, memory, broken image). Ingestion continues one page at a time. |
| `RudixPageWorkersLost`, log `ingestion.page_worker_lost` (`reason`, `first_page`) | `crashed`: usually the container's memory limit; lower `INGEST_CPU_BUDGET` or raise the limit. The pages ran again. |
| `RudixPagesLost`, log `ingestion.page_lost` (`page`, `reason`, document, organization, run) | `crashed`: the page ended two processes and the stage failed (`PAGE_WORKER_LOST`); when the retries fail too, raise the memory limit or inspect the file. `timed_out` with a page time limit set: the page has no text in the index; raise or remove the limit and reindex the document. |
| Log `ingestion.page_workers_open_failed` | The file cannot be opened (damaged or encrypted). Nothing to operate: the task process reports it on the document. |
| Log `ingestion.page_slots_unavailable` | The slot directory cannot be used (owner, read-only volume): every task runs one page at a time. |
| `RudixEmbeddingRateLimited` | Provider quota below what the workers ask for: lower `EMBEDDING_MAX_CONCURRENT_BATCHES` or the ingest replicas, or raise the quota. |

Measure with a throwaway PostgreSQL (the database name must contain `bench` or `test`); no
provider, Qdrant, object storage, or broker is contacted:

    python scripts/ingest_e2e_benchmark.py --label before \
      --database-url postgresql+asyncpg://...@127.0.0.1:5432/rudix_bench

### Stage engines: Python, docproc, or shadow (1.5.0, R15-03)

Four settings pick the engine of the CPU-bound stages: `INGEST_OCR_ENGINE`,
`INGEST_PDF_ENGINE` (PDF documents only), `INGEST_CHUNK_ENGINE`, and `INGEST_CLEAN_ENGINE`
(text normalization, with language detection and DLP counting on docproc). Each is `python` (default, the 1.0.0 behaviour; docproc is never
called), `rust`, or `shadow`. `rust` or `shadow` on any stage needs `DOCPROC_URL` and
`DOCPROC_SHARED_SECRET` (the service's secret, 32+ bytes); the worker refuses to start
without them.

- `rust`: the worker calls the Rust service (`app/clients/docproc_client.py`, one fresh
  HMAC token per attempt, retries on `429`, retryable `5xx`, timeouts, and connection
  errors) and uses its result. Any failure, including an unexpected error in the client
  path (reason `internal`), runs the Python path for that stage, so a stopped or slow
  service never fails a document: `DOCPROC_CALL_BUDGET_SECONDS` (180) bounds a whole call,
  every attempt and backoff included, and then falls back with `timeout`. Celery time-limit
  exceptions are never turned into a fallback. `rudix_docproc_fallback_total{stage,reason}`
  counts it. Reasons: `not_implemented` (the service build lacks the operation),
  `unsupported` (this backend cannot use the result, the object is outside the
  organization's folder, the chunking strategy stays in Python, or page text cannot be
  encoded as UTF-8), `stage_input_failed` (the text stages could not write their staged
  input to object storage), `unavailable`, `timeout`, `busy`, `internal`, `bad_response`, `bad_manifest`, `rejected`
  (`4xx`: check the secret and clocks), `circuit_open`, `not_configured`.
- `shadow`: Python stays the source of truth. The docproc call runs at the same time (no
  retries). Once Python is done the stage waits at most `DOCPROC_SHADOW_WAIT_SECONDS` (30)
  more for it; a slower call is cancelled, recorded as `timeout`, and counted as a failure
  by the circuit breaker, so a slow service adds at most that much to the stage and a
  hanging one opens the circuit. A task time limit or a cancellation of the stage is never
  recorded as a shadow outcome: it ends the stage as it would on the `python` engine. Only fingerprints are compared: counts and short SHA-256 hashes of page
  numbers, texts, and token counts, never text. `rudix_docproc_shadow_total{stage,outcome}`
  (`match`, `mismatch`, or a failure reason) and
  `rudix_docproc_shadow_diff_fields_total{stage,field}` record the outcome.
- Every non-`python` outcome is also a pipeline-explorer event (node `docproc`, outputs
  `stage`, `engine`, `outcome`, `reason` or the two fingerprints and the differing fields)
  and a `document.pipeline.stage` log line.
- Circuit breaker (per worker process): after `DOCPROC_BREAKER_FAILURE_THRESHOLD` (5)
  consecutive failed calls every stage falls back at once (`circuit_open`) until
  `DOCPROC_BREAKER_RESET_SECONDS` (30) let one probe through. Only retryable failures
  (`busy`, `timeout`, `unavailable`, `internal`, `bad_response`) count; a non-retryable
  answer (`rejected`, `not_implemented`) shows the service is reachable, so it resets the
  count and closes a half-open circuit.
- Time budget: the worker refuses to start when an engine is not `python` and, for any
  ingestion task, the docproc calls it can make (2 for `documents.ingest.extract`, 1 for
  `clean_detect` and `chunk`, 4 for the inline `documents.process` and `documents.reindex`)
  times the larger of `DOCPROC_CALL_BUDGET_SECONDS` and `DOCPROC_SHADOW_WAIT_SECONDS`
  exceed half of that task's soft time limit; the other half is left for the Python path.
- Other settings: `DOCPROC_TOKEN_TTL_SECONDS` (120, at most the service's 300),
  `DOCPROC_CONNECT_TIMEOUT_SECONDS` (2), `DOCPROC_REQUEST_TIMEOUT_SECONDS` (300, one attempt),
  `DOCPROC_MAX_RETRIES` (2), `DOCPROC_RETRY_BACKOFF_SECONDS` (0.5, doubling) up to
  `DOCPROC_RETRY_BACKOFF_MAX_SECONDS` (10; a `Retry-After` is honoured up to this cap).
  The call budget caps the per-attempt timeout too.
- Idempotency: a job's `request_id` is `<document>.<version>.<stage>.<engine>` (version is
  the document's current F253 version id, or `base`) and its `result_key` option is
  `<document prefix>/docproc/<version>/<stage>-<engine>.json`, so retries and redelivered
  tasks ask for the same result object. Only objects under `uploads/<organization>/` of the
  document's own organization are ever sent; anything else falls back (`unsupported`).

State in this build: OCR (R15-04), PDF extraction (R15-05), and cleaning and chunking
(R15-06) run on the service.

OCR on the service (`INGEST_OCR_ENGINE`, R15-04):

- The worker sends the candidate pages, the resolved Tesseract languages (F232), and the
  Python settings (`OCR_IMAGE_DPI`, `OCR_MAX_PAGES`, `OCR_PAGE_TIMEOUT_SECONDS`). The service
  renders the pages with PDFium, recognizes them in parallel, writes the result (with page
  text) to the job's `result_key`, and answers with a manifest without text.
- `rust` reads that object from the document's bucket, checks its size and SHA-256 against
  the manifest, and uses it as the stage result; a manifest naming any other key, or a
  result that does not match, falls back with reason `bad_manifest`. `shadow` compares the
  manifest's fingerprint (page counts and hashes of page numbers, statuses, and text) with
  the Python result's.
- The service reproduces the `pymupdf` recognizer and has no layout, tables, line places, or
  picture reading. For a shadow or rust soak set `OCR_RECOGNIZER=pymupdf`,
  `OCR_READ_PICTURES=false`, and `PDF_EXTRACTION_ALIGNED_TABLES=false`; otherwise the
  fingerprints differ by design, and `rust` loses that accuracy.
- The page confidence that F299 classifies is the character-density value of the `pymupdf`
  recognizer, computed identically by the service; the service also reports Tesseract's own mean word confidence,
  stored as `tesseract_confidence` per page and `avg_tesseract_confidence` in the document's
  OCR quality snapshot (only when the service produced the result).
- A request naming a language the service does not have (`DOCPROC_OCR_LANGUAGES`, checked
  against the installed traineddata at start) is refused with `invalid_request` and falls
  back (`rejected`). Without PDFium the service answers `501` for OCR (`not_implemented`).
- Results stay under `<document prefix>/docproc/`, so deleting the document removes them
  with its other objects. A retry with the same source and options gets the stored result
  back (`rudix_docproc_ocr_reused_total`) instead of running OCR again, unless a page of it
  failed for a transient reason (`page_timeout`, `recognize_failed`, `cancelled`) or hit
  the pixel limit (`page_too_large`, so a raised `DOCPROC_MAX_PAGE_PIXELS` takes effect):
  then OCR runs again.
- Unlike the Python path, which ignores `OCR_PAGE_TIMEOUT_SECONDS`, the service fails a
  page over its budget (`page_timeout`, no text). The budget counts rendering and
  recognition only, not the wait for a pool thread, so load alone does not drop text; a
  rising `rudix_docproc_ocr_pages_total{outcome="page_timeout"}` share means slow pages, not
  contention.
- A request that times out stops further pages, but its pages already in flight run to the
  end and keep the job slot (`DOCPROC_MAX_CONCURRENT_JOBS`) until they finish, so abandoned
  jobs stay within the memory budget.
- Parity and throughput: [roadmap/V1_5_0_OCR_PARITY.md](./roadmap/V1_5_0_OCR_PARITY.md).

PDF extraction on the service (`INGEST_PDF_ENGINE`, R15-05):

- Only the advanced extraction path (`FEATURE_ENABLE_ADVANCED_PDF_EXTRACTION`, default on)
  goes to the service; with the legacy path the stage falls back (`unsupported`). The worker
  sends `PDF_EXTRACTION_MAX_PAGES`, `PDF_EXTRACTION_ENABLE_TABLES`,
  `PDF_EXTRACTION_ENABLE_IMAGES`, and `OCR_MIN_TEXT_CHARS_PER_PAGE`. The service reads the
  pages with PDFium (one thread per job), analyses them on a pool
  (`DOCPROC_EXTRACT_THREADS`), writes the result (blocks, tables, image boxes, page
  statistics) to the job's `result_key`, and answers with a manifest without text.
- With `DOCPROC_ISOLATE_PDFIUM` (default on) the PDFium part of each OCR and extraction job
  runs in a worker process the service kills at its deadline. A crafted PDF that keeps
  PDFium busy shows up as a `timeout` fallback and `rudix_docproc_worker_exits_total{outcome="killed"}`;
  a PDFium crash as a `pdf_malformed` fallback, `outcome="crashed"`, and a `worker_failed`
  service log with the exit status; one that needs more than `DOCPROC_WORKER_MEMORY_BYTES` as
  a `pdf_malformed` fallback, `outcome="memory_limit"`, and a `worker_memory_limit` log. Either way only that document falls back to Python.
- When the service is not sure about a document it says so in the manifest's `route`, and
  the stage runs the Python path with that reason (`table_low_confidence`,
  `table_too_complex`, `rotated_page`, `page_too_complex`, `form_content`, `page_limit`;
  an unknown reason counts as `routed`). Nothing is read or written before that decision.
  A rising `rudix_docproc_fallback_total{stage="pdf",reason="table_low_confidence"}` means
  documents with merged-cell or irregular tables, which stay on Python by design.
- Otherwise `rust` reads the result object (size and SHA-256 checked against the manifest,
  only the key it asked for), rebuilds the Python page objects, classifies the document
  profile with the Python rules, then writes the pages (OCR candidates held back as on the
  Python path), the extraction snapshot (`extraction_engine` `docproc`), and the stage log.
  Table blocks, and so table chunk metadata, also carry `extraction_engine` `docproc`
  (`pymupdf` on the Python path); this is intended and marks the producing engine.
  A malformed result falls back (`bad_manifest`) before anything is written; a write error
  after that fails the stage like a Python write error (no fallback, so pages are never
  written twice). `shadow` compares the manifest fingerprint (pages, characters, tables,
  hashes of page numbers and section text) with the Python page sink's.
- Encrypted PDF: the service answers `pdf_encrypted` and the stage fails with
  `PDF_ENCRYPTED` (as on the Python path) without running Python; the pipeline event has
  outcome `failed`. A PDF PDFium cannot open (`pdf_malformed`) runs the Python path, which
  repairs more files. Without PDFium `/v1/extract` answers `501` (`not_implemented`).
- A retry with the same source and options gets the stored result back
  (`rudix_docproc_extract_reused_total`) unless pages were cut short by cancellation.
- Parity and throughput: [roadmap/V1_5_0_PDF_PARITY.md](./roadmap/V1_5_0_PDF_PARITY.md).

Cleaning and chunking on the service (`INGEST_CLEAN_ENGINE`, `INGEST_CHUNK_ENGINE`, R15-06):

- Both stages read their pages from stage artifacts in PostgreSQL, which the service cannot
  read. Before the call the worker writes the pages (text only) to
  `<document prefix>/docproc/<version>/<stage>-<engine>-input.json` and sends that key as
  the job's `object_key`; the service accepts no other input for these operations and
  never writes outside `<document prefix>/docproc/`. The object is written again on a
  retry and removed with the document's other objects. A failed write falls back
  (`stage_input_failed`); page text with a lone surrogate cannot be written as UTF-8 and
  falls back (`unsupported`).
- Clean (`/v1/normalize-scan`): one pass cleans the pages, detects the language, and counts
  DLP findings over the cleaned text. `rust` uses that language instead of detecting again
  (an admin language override still wins) and keeps the finding counts, never matched
  text, in the clean stage metrics (`docproc_dlp`). The dlp stage then applies
  `DLP_ACTION` and `DLP_MIN_FINDINGS` to those counts without reading the text again, so
  `warn`, `quarantine`, and `reject` behave as on the Python path. The service's patterns
  are generated from the Python ones (`backend/scripts/docproc_text_parity.py patterns`);
  a change to `dlp_service._DLP_PATTERNS` must regenerate them, or CI fails.
- Chunk (`/v1/chunk`): the worker sends the strategy, sizes, `min_tokens`, and the encoding
  it resolves from the embedding model. `token_recursive`, `token_fixed`,
  `paragraph_recursive`, `sentence_window`, `page_aware`, and `heading_aware` run on the
  service; `structured` (the default), `hierarchical`, and `adaptive_hybrid` fall back (`unsupported`) without a call.
  The worker computes `chunk_hash` from the returned text, so embedding reuse is unchanged.
- `rust` reads the result object (only the key it asked for, size and SHA-256 checked) and
  checks pages, statistics, language, DLP counts, strategy, encoding, and chunk indexes;
  anything unexpected falls back (`bad_manifest`). `shadow` compares fingerprints: for
  clean, page and character counts, the DLP finding total, and hashes of page numbers,
  text, statistics, language, and DLP counts; for chunk, chunk and token counts and hashes
  of text, token counts, and page numbers.
- A retry with the same staged input and options gets the stored result back
  (`rudix_docproc_text_jobs_total{outcome="reused"}`).
- Parity and timing: [roadmap/V1_5_0_TEXT_PARITY.md](./roadmap/V1_5_0_TEXT_PARITY.md).

Security review (R15-07) signals on the service side:

- `rudix_docproc_rejections_total{reason="token_replayed"}` above zero: a token was presented
  twice. The backend signs a fresh nonce per attempt, so this is never a retry; look for
  something other than the workers calling the service and rotate `DOCPROC_SHARED_SECRET`.
- `reason="nonce_cache_full"`: more unexpired tokens than `DOCPROC_NONCE_CACHE_SIZE`; the
  worker retries (`busy`). Raise the size or lower `DOCPROC_TOKEN_TTL_SECONDS`.
- `rudix_docproc_fallback_total{stage="clean"}` or `{stage="chunk"}` with
  `reason="rejected"` and `payload_too_large` on the service: a staged input over the job
  memory budget (size times 8 above `DOCPROC_MAX_JOB_MEMORY_BYTES`); the stage ran in
  Python. Expected only when the limit was lowered below the defaults.
- `pdf_malformed` for files that are not PDFs at all: the header check refuses them before
  PDFium; the Python path then fails them as before.
- A failed `Docproc fuzz` run: download the `docproc-fuzz-<target>` artifact, reproduce with
  `cargo +nightly fuzz run <target> <artifact>`, and handle it as a security report
  (`docs/11_SECURITY_AND_PRODUCTION_CHECKLIST.md`, "docproc threat model"). A `pdf` run that
  only ends at an ignored timeout or memory limit passes with a warning.

### Rolling the engines out (1.5.0, R15-08)

Order OCR, PDF, chunking, cleaning; each stage `python` -> `shadow` soak -> `rust` soak on
staging, then on each production environment, and a stage takes `rust` only after the earlier
ones. Gates (parity, fallback rate, no rise in failed stage runs) come from
`python scripts/docproc_rollout_gate.py` (from `backend/`), which reports and never switches.
Setting a stage back to `python` and restarting the `ingest` pool is the rollback.
`WORKER_POOL_INGEST_CONCURRENCY` keeps its default; raise it in steps only while
`rudix_docproc_jobs_queued` stays near zero and the database connection budget holds.
Procedure, thresholds, and the open decisions: [roadmap/V1_5_0_ROLLOUT.md](./roadmap/V1_5_0_ROLLOUT.md).

## Failure Modes and Recovery

| Symptom | Cause | Recovery |
|---|---|---|
| Document `processing` for long, stage rows `running` with an old heartbeat | Worker died; message lost or broker restarted | Wait for `documents.reap_stale`; it re-queues with `resume_run_id`. Check `document.processing.reaped` logs. |
| Stage task logs `ingestion.stage_task.lease_held` repeatedly | Another delivery holds a fresh lease (duplicate message) | None: the live delivery finishes the stage. If its worker died, the lease expires after `INGEST_STAGE_LEASE_SECONDS`. |
| `ingestion.stage_task.superseded` | A newer claim (reindex, force, reaper) owns the document | None: the newer run continues. |
| `ingestion.stage.dispatch_failed` | Broker unavailable during a hand-off | The current stage message is retried; its stage is completed, so the retry only publishes the next stage. |
| Rows `pending` in `outbox_messages` | Broker outage at request time | `outbox.relay` publishes them; check `rudix_outbox_messages_total{outcome="relayed"}`. |
| Rows `failed` in `outbox_messages` (not `cancelled`) | Broker down for `OUTBOX_MAX_ATTEMPTS` relay attempts | Fix the broker, then `UPDATE outbox_messages SET status='pending', attempts=0, available_at=now() WHERE status='failed' AND last_error <> 'cancelled';` |
| `graph_relations_status = failed` or `partial`, document `indexed` (1.4.0) | Neo4j unavailable or a write batch failed | The next change to the document, or the next ingestion, syncs again (idempotent); no manual step. |
| `delete_graph` stage `failed` event on a document delete (1.4.0) | Neo4j unavailable during the delete | The document is still deleted, but its graph node and edges remain (no Postgres check in the consistency script, and a second `documents.delete` is skipped for a `deleted` document). Relation syncs ignore the document and never add edges to it; removing the leftover node is left to the R14-10 backfill repair (follow-up). |
| `graph_extraction_status = failed`, document `indexed` | Graph extraction failed (strict modes included) | `POST /api/v1/documents/{id}/graph/reindex`. |
| `task.tenant_mismatch` warning | A message named another organisation than the document's | Investigate the publisher; nothing was written. |
| `FailedJob` for `documents.process` with `metadata.stage` | Stage failed after retries | Dashboard retry resumes the run at that stage. |

Rollback: set `INGEST_PIPELINE_MODE=inline` to run all stages in one task (in-flight stage
messages still finish). Drain the outbox before downgrading migration `20261128_0002`.

## 6. Security Considerations

- Stage artifacts are copies of document text: they are deleted when a run finishes, when a
  permanent failure ends it, by the TTL purge, and with the document.
- Outbox kwargs hold ids, flags, and the chunking profile only; `last_error` stores the
  exception class name, never broker URLs or messages.
- Worker logs carry document, organisation, and run ids, never document text.

## Connector sync

R06-11 (0.6.0). Design: `docs/16_CONNECTOR_PLATFORM.md` (Sync Lifecycle and Checkpoints);
operator steps: `docs/17_CONNECTOR_OPERATIONS_RUNBOOK.md`.

- **Tasks.** `connectors.sync.run` (connector sync queue) runs or resumes one run;
  `connectors.sync.schedule_poll` (beat) claims due jobs with one `FOR UPDATE SKIP LOCKED`
  query on `connector_sync_jobs.next_run_at`; `connectors.sync.reap` (beat, every
  `CONNECTOR_SYNC_REAP_INTERVAL_SECONDS`, `maintenance_session()`) releases and re-enqueues
  `running` runs whose heartbeat is older than `CONNECTOR_SYNC_STALE_SECONDS`, runs whose wait is
  over and that nobody continued, and `queued` runs no worker took (after
  `CONNECTOR_SYNC_QUEUED_RESEND_SECONDS`, then after twice as long each time). A second message is
  harmless: the lease lets one run.
- **Transactions.** A lease transaction, then one transaction per provider page; no
  transaction is open during the provider call. Each page commit carries its checkpoint, its
  counters, the heartbeat, and the outbox rows of the documents it created, and is published
  right after the commit. The lease owner is the Celery request id, so a redelivery of the
  same message re-takes its lease; a page commit by a worker that lost its lease is rolled
  back.
- **Resume.** Broker redelivery after a crash, a reap, or a long Retry-After continue from
  `checkpoint_cursor` with the persisted counters. Full-sync tombstones use
  `external_items.last_seen_sync_run_id`, written per page, so a resume never tombstones what
  an earlier attempt saw.
- **Settings.** `CONNECTOR_SYNC_STALE_SECONDS` (600), `CONNECTOR_SYNC_CANCEL_CHECK_ITEMS`
  (50), `CONNECTOR_SYNC_PAGE_SIZE` (100), `CONNECTOR_SYNC_POLL_BATCH_SIZE` (100),
  `CONNECTOR_SYNC_MAX_CONCURRENT_PER_ORG` and `_PER_CONNECTION` (0 = off),
  `CONNECTOR_SYNC_CAP_RETRY_SECONDS` (60), `CONNECTOR_SYNC_MAX_INLINE_BACKOFF_SECONDS` (60),
  `CONNECTOR_SYNC_MAX_INLINE_RETRIES` (5), `CONNECTOR_SYNC_TOMBSTONE_BATCH_SIZE` (500),
  `CONNECTOR_SYNC_REAP_INTERVAL_SECONDS` (120), `CONNECTOR_SYNC_FULL_PASS_DAYS` (7, 0 = never),
  `CONNECTOR_INGEST_MAX_ATTEMPTS` (5).
- **Time.** The heartbeat is written every 15 seconds beside the work, so a slow call keeps its
  lease. One call ends after `CONNECTOR_SYNC_CALL_TIMEOUT_SECONDS` (300), a run without a committed
  step after `CONNECTOR_SYNC_STALL_SECONDS` (900). A task takes no new page after
  `CONNECTOR_SYNC_RUN_BUDGET_SECONDS` (700, less when its soft time limit is lower) and hands the
  run to a new task. The soft time limit inside a page gives the run back at its checkpoint.
- **Limits without progress.** `CONNECTOR_SYNC_MAX_RESUMES` (5), `CONNECTOR_SYNC_MAX_RETRIES` (6,
  pauses from `CONNECTOR_SYNC_RETRY_BASE_SECONDS` 60 to `_MAX_SECONDS` 1800),
  `CONNECTOR_SYNC_MAX_DEFERRALS` (24, each at most `CONNECTOR_SYNC_MAX_WAIT_SECONDS` 3600). Every
  committed step sets the counts back to 0.
- **Tenancy.** The task runs bound to its `organization_id`; every query is scoped by the
  run's organization and connection; adapter items naming another organization or
  connection are skipped and counted in `rudix_worker_tenant_mismatch_total`.

| Symptom | Cause | Recovery |
|---|---|---|
| Run `running`, `checkpoint_at` not moving, `lease_owner` empty | Waiting for a provider Retry-After (`heartbeat_at` is the resume time) | None; it is re-enqueued with the countdown. |
| Run `running`, heartbeat old, `lease_owner` set | Worker died | `connectors.sync.reap` re-enqueues it; check beat and the connector sync worker. |
| Run `queued`, `rudix_connector_sync_deferred_total{reason=~".*_cap"}` rising | Concurrency cap | Wait, or raise the cap. |
| `connector.sync.lease_lost` | The worker could not write its heartbeat for `CONNECTOR_SYNC_STALE_SECONDS` and another worker took over | Check the database connection of the worker; the page is rolled back and done again by the new owner. |
| Run `failed`, `error_details.code` `worker_lost` | The worker died `CONNECTOR_SYNC_MAX_RESUMES` times at the same page | Check the worker's memory limit and its last log lines. |
| Documents of a sync stay `pending_scan` | Outbox rows pending (broker outage) | `outbox.relay` publishes them (`rudix_outbox_messages_total{task="documents.process"}`). |

Rollback: none is needed for data (no migration in R06-11; the columns came with
`20261128_0002`). An older worker build ignores the checkpoint columns and runs a whole sync
in one transaction; runs left `running` by the new build are then picked up only after a
manual retry.

## Chunk tenant backfill and NOT NULL

`0.6.0` (R06-09) gives `document_chunks` a tenant column (`organization_id`) and a
language-aware full-text vector (`fts_config`, `fts_vector`). The chunk stage writes them
for every new chunk. Rows written before `0.6.0` stay NULL until the backfill. Until the
operator step below, the table has no RLS policy (`RLS_PENDING_TABLES`), and the ORM
tenant guard does not filter it, so unbackfilled rows stay visible.

1. Point `DATABASE_MAINTENANCE_URL` at the `BYPASSRLS` role (`rudix_maintenance`), so
   documents are visible under strict RLS.
2. Run the backfill, either as a task or synchronously:
   - task: `celery -A app.workers.celery_app call documents.chunks.backfill_tenant`
     (reindex queue). It runs up to 20 batches, then re-enqueues itself with its cursor;
   - script: `cd backend && .venv/bin/python scripts/backfill_chunk_tenant.py`
     (`--dry-run` prints `remaining=N` and changes nothing; `--batch-size`, `--cursor`,
     `--max-batches`). It prints one line per batch.

   Each batch updates `CHUNK_BACKFILL_BATCH_SIZE` rows (default 1000) by primary-key
   order in its own short transaction, with `SET LOCAL lock_timeout`
   (`CHUNK_BACKFILL_LOCK_TIMEOUT_MS`, default 2000) and `statement_timeout`
   (`CHUNK_BACKFILL_STATEMENT_TIMEOUT_MS`, default 30000). It only touches rows whose
   `organization_id` is NULL, so a rerun is a no-op on finished rows. A lock or statement
   timeout retries the task from the same cursor. Progress:
   `rudix_chunk_backfill_rows_total` and `documents.chunks.backfill_tenant.progress` logs.
3. When `scripts/backfill_chunk_tenant.py --dry-run` prints `remaining=0`, apply the
   operator SQL. Run it without `psql -1`, because each step must commit on its own:

   ```bash
   psql "$DATABASE_MIGRATION_URL_PSQL" -v ON_ERROR_STOP=1 -f deploy/sql/document_chunks_not_null.sql
   ```

   It refuses to run while any NULL remains. It then adds
   `CHECK (organization_id IS NOT NULL) NOT VALID` and validates it (the scan does not
   block reads or writes). Next it sets `NOT NULL`, which uses the validated check instead
   of a second scan, and drops the check. Last, it enables RLS with the strict tenant
   policy. Each statement waits at most 5 s for its lock, and the script is safe to
   rerun. If `deploy/sql/force_rls.sql` is already applied, also run
   `ALTER TABLE document_chunks FORCE ROW LEVEL SECURITY;`.
4. Set `KEYWORD_SEARCH_TENANT_COLUMN=on`, or leave `auto`. In `auto` mode each process
   checks for NULL rows once, on its first keyword search, and keeps the answer. API and
   worker processes that started before the backfill finished keep the join path until
   they restart.

Rollback: `deploy/sql/document_chunks_not_null_revert.sql` (drops the policy, disables
RLS, drops `NOT NULL`). Set `KEYWORD_SEARCH_TENANT_COLUMN=auto` or `off` first. The
columns themselves are additive (migration `20261128_0002`) and need no rollback.
Both SQL files are generated by `backend/scripts/render_chunk_not_null_sql.py`; check them
with `--check`.

## Keyword search settings

| Setting | Default | Effect |
|---|---|---|
| `KEYWORD_SEARCH_MULTILINGUAL` | `false` | `true` also matches `fts_vector` with the question's text search configuration (German, Spanish, French, English; others `simple`). The English column stays a second match, so no previous result is lost. |
| `KEYWORD_SEARCH_TENANT_COLUMN` | `auto` | `on`: scope by `document_chunks.organization_id` (index `idx_chunks_org_document`). `off`: scope by the owning document, as before. `auto`: `on` once no NULL row remains, checked once per process (restart processes that started before the backfill finished). Use `on` only after the backfill. |
| `KEYWORD_SEARCH_CANDIDATE_LIMIT` | `1000` | Matches ranked per search (the first ones in index scan order). `0` ranks every match. When more chunks match than the limit, the candidates follow storage order, not relevance: a better-ranked chunk outside them is not returned. Common terms in large organisations are affected first, so compare `1000` with `0` on the staging accuracy gate. |

Staging step, after the backfill and the NOT NULL step: turn on
`FEATURE_ENABLE_HYBRID_RETRIEVAL`, `FEATURE_ENABLE_CONTEXT_PACKING` and
`KEYWORD_SEARCH_MULTILINGUAL`. Then run the live accuracy gate
(`ci/scripts/accuracy_eval_runner.py`, nightly `accuracy-eval.yml`) before and after the
change, and keep them on only if the gate passes. The defaults stay off in `0.6.0`. The
deterministic accuracy smoke (`pytest -m accuracy_smoke`) already passes with all three
on. Run the keyword p95 load check as the table grows (R03-09) on staging, with
`KEYWORD_SEARCH_CANDIDATE_LIMIT` at its default.

Graph writes (R06-10): `GRAPH_WRITE_BATCH_SIZE` (default 200) sets the rows per Neo4j write
transaction. `ENTITY_EXTRACTION_MAX_CONCURRENT_BATCHES` and
`RELATION_EXTRACTION_MAX_CONCURRENT_BATCHES` (default 1) set the LLM batches in flight
per document. Watch `rudix_graph_write_batches_total{outcome="failed"}`. Run graph
extraction once against a real Neo4j instance on staging before you raise the
concurrency.

## Worker platform (R06-03, R06-04, R06-05)

Package C1. Settings are in `app/core/settings/workers.py` (`# anchor: C1`), the code in
`app/workers/{time_limits,pools,queues,dead_letter,queue_metrics}.py`. Deployment details
are in [10_DEPLOYMENT_DOCKER.md](./10_DEPLOYMENT_DOCKER.md#worker-pools-and-rabbitmq-060).

### Worker pools

| Pool (service) | Queues | Load |
|---|---|---|
| `ingest` (`worker-ingest`) | `documents.processing` (extract to finalize), `documents.deletion`, `documents.reindex` | CPU-bound (OCR, parsing) |
| `graph` (`worker-graph`) | `documents.graph` | I/O-bound (LLM, Neo4j) |
| `sync` (`worker-sync`) | `connectors.sync` | I/O-bound (provider APIs) |
| `eval` (`worker-eval`) | `evaluations` | Mixed, isolated from uploads |
| `default` (`worker-default`) | `default`, `email`, `agents`; dead-letter consumer; queue depth sampler | Light |

- Start one locally: `cd backend && make run-worker-pool POOL=ingest`; in compose,
  `python -m app.workers.pools <name>`. The command is logged by Celery at start
  (`-Q`, `--concurrency`, node name `<pool>@<host>`).
- Check a pool: `celery -A app.workers.celery_app:celery_app inspect ping -d ingest@<host>`
  and `inspect active_queues -d ingest@<host>`.
- Uploads waiting behind something: `rudix_celery_queue_wait_seconds{queue}` p95 per queue
  (dashboard `07 - Rudix Worker Pools & Queues`). A long wait on one queue with idle others
  means that pool needs concurrency or replicas, not the others.
- A queue that no pool lists keeps its messages: `rudix_celery_queue_consumers{queue} == 0`
  with depth above zero raises `RudixCeleryQueueWithoutConsumers`. Fix
  `WORKER_POOL_<NAME>_QUEUES`.

### Time limits

Every task has a soft limit (Celery raises `SoftTimeLimitExceeded` inside the task, which can
clean up) and a hard limit (the child process is killed). Built-in values:

| Task | Soft / hard (s) |
|---|---|
| `documents.ingest.extract`, `documents.graph_extract`, `documents.process`, `documents.reindex`, `documents.graph_reindex`, `evaluations.run`, `safety_evals.run`, `connectors.sync.run`, `maintenance.retention.purge`, `agents.traces.purge` | 1500 / 1620 |
| `documents.ingest.embed` | 900 / 960 |
| `documents.ingest.clean_detect`, `.dlp`, `.chunk`, `documents.delete`, `documents.backfill` | 600 / 660 |
| `documents.ingest.index`, `.finalize` | 300 / 360 |
| every other task | `CELERY_TASK_DEFAULT_SOFT_TIME_LIMIT` / `CELERY_TASK_DEFAULT_TIME_LIMIT` (300 / 360) |

Override per task with `CELERY_TASK_TIME_LIMITS='{"evaluations.run": {"soft": 1700, "hard":
1750}}'`; entries merge over the built-in ones. Every hard limit must stay below
`CELERY_BROKER_CONSUMER_TIMEOUT_SECONDS` (1800, equal to `consumer_timeout` in
`infra/rabbitmq/rabbitmq.conf`): RabbitMQ closes the channel of a consumer that keeps a
delivery unacknowledged longer and redelivers the message while the task still runs. At
start a worker logs `worker.time_limit_exceeds_consumer_timeout` for every offending task and,
in staging and production, exits. To run a longer task, raise both timeouts together.

What a limit leaves behind:

- `FailedJob` with `error_code` `task_soft_time_limit` or `task_time_limit` (was the class
  name before 0.6.0), so the dashboard can filter them; retryable as before.
- A document task marks the document `failed` with document error code
  `task_soft_time_limit` / `task_time_limit`, category `infrastructure`, retryable, and the
  stage of the stage task (`unknown` for `documents.process` in inline mode). Existing error
  details on the exception (for example an OCR timeout) are kept.
- Chain stage tasks keep their artifacts on such a failure (retryable), so a dashboard retry
  resumes the run at that stage; the embed stage resumes from its last completed batch.
- `rudix_celery_task_time_limit_total{task,kind}`. Hard limits are counted in the worker's
  main process, which serves the metrics port; soft limits run `on_failure` in the prefork
  child, so use the `FailedJob` rows for those (since 0.8.0 the child's count is exported
  too when the pool collects in multiprocess mode, R08-09).

Recycling: `CELERY_WORKER_MAX_TASKS_PER_CHILD` (200) and
`CELERY_WORKER_MAX_MEMORY_PER_CHILD_KB` (0 = off) replace a child after its current task. A
new child drops the database pool and event loop it inherited from the main process (which
uses them for the dead-letter consumer and hard-limit failures).

### Dead-letter queue and quorum cut-over

With `CELERY_QUEUE_TYPE=quorum`, RabbitMQ dead-letters a message after
`CELERY_DELIVERY_LIMIT` deliveries without an ack (a task that kills its worker every time, a
payload that crashes the consumer) to `rudix.dlx` -> `rudix.dead_letter`. Every quorum-mode
worker declares that exchange, queue, and binding at start (RabbitMQ drops dead letters that
route nowhere); the queue is never in `task_queues`, so a worker without `-Q` does not execute
dead letters. `worker-default` reads it with a consumer bootstep that never runs the task. Per message it writes one
`FailedJob`: `job_type='dead_letter'`, `error_code='delivery_limit_exceeded'`,
`is_retryable=true`, the tenant of the message's `organization_id`, the task identity a
dashboard retry needs (stage tasks map to `documents.process` / `documents.reindex` with
`metadata.stage` and `run_id`, as for stage failures), and `metadata.dead_letter` (original
task, original queue, reason, death count). Then it acks. A second copy of the same task id
is acked without a second row. A message without a tenant is logged
(`dead_letter.no_tenant`) and acked; a malformed one (`dead_letter.malformed`) is acked and
never requeued; a database error requeues it (`dead_letter.persist_failed`). The failed job
dashboard lists the rows under the job type `Dead letter`; retry them there after fixing the
cause.

Cut-over from classic to quorum (staging first; RabbitMQ 3.8 or later):

1. Choose new names for every task queue, for example with a `.q` suffix:
   `CELERY_TASK_DEFAULT_QUEUE=default.q`, `CELERY_QUEUE_DOCUMENTS_PROCESSING`,
   `_DELETION`, `_REINDEX`, `CELERY_QUEUE_EVALUATIONS`, `CELERY_QUEUE_CONNECTOR_SYNC`,
   `CELERY_QUEUE_EMAIL`, `CELERY_QUEUE_DOCUMENTS_GRAPH` (and `CELERY_QUEUE_DOCUMENTS_EMBEDDING`
   when it is set, `CELERY_QUEUE_AGENTS` once C2 is deployed), each `<old name>.q`. Add
   `CELERY_QUEUE_TYPE=quorum` and, if wanted, `CELERY_DELIVERY_LIMIT`. Unset
   `WORKER_POOL_<NAME>_QUEUES` overrides or rename their entries too.
2. Note the old names and that `rabbitmqctl list_queues name type messages consumers` shows
   them as `classic`.
3. Deploy the new environment to `api`, `beat`, and the five pools. New publications go to
   the new quorum queues through `rudix.tasks`; Celery also declares its `celery_delayed_*`
   exchanges and queues for countdown and ETA retries. Outbox rows are published with the
   queue they stored, and the new configuration would declare a stored old name as a quorum
   queue (`PRECONDITION_FAILED` while the classic queue exists). Deploy when
   `SELECT count(*) FROM outbox_messages WHERE status = 'pending'` is 0; rows left behind can
   be pointed at the new names with `UPDATE outbox_messages SET queue = queue || '.q',
   attempts = 0, available_at = now(), status = 'pending' WHERE status IN ('pending',
   'failed') AND last_error IS DISTINCT FROM 'cancelled' AND queue NOT LIKE '%.q'`. Failed
   job dashboard retries follow the current route of the task, not the queue stored on the
   row, so they reach the new queues.
4. Drain the old classic queues with one temporary worker on the previous configuration
   (classic type, old names, all old queues):

   ```bash
   docker compose -f docker-compose.<env>.yml run --rm --no-deps \
     -e CELERY_QUEUE_TYPE=classic -e CELERY_TASK_DEFAULT_QUEUE=default \
     -e CELERY_QUEUE_DOCUMENTS_PROCESSING=documents.processing \
     -e CELERY_QUEUE_DOCUMENTS_DELETION=documents.deletion \
     -e CELERY_QUEUE_DOCUMENTS_REINDEX=documents.reindex \
     -e CELERY_QUEUE_EVALUATIONS=evaluations -e CELERY_QUEUE_CONNECTOR_SYNC=connectors.sync \
     -e CELERY_QUEUE_EMAIL=email -e CELERY_QUEUE_DOCUMENTS_GRAPH=documents.graph \
     worker-default python -m celery -A app.workers.celery_app:celery_app worker \
     -Q default,documents.processing,documents.deletion,documents.reindex,evaluations,connectors.sync,email,documents.graph \
     --concurrency 2 -n drain@%h
   ```

   Hand-offs and retries of drained tasks stay on the old queues, which this worker consumes.
5. When `rabbitmqctl list_queues name messages messages_unacknowledged` shows 0 and 0 for every
   old queue for a few minutes (and no `pending` outbox row names an old queue:
   `SELECT queue, count(*) FROM outbox_messages WHERE status = 'pending' GROUP BY queue`),
   stop the drain worker and delete the old queues (`rabbitmqctl delete_queue <name>`).
6. Verify: `rabbitmqctl list_queues name type arguments` shows `quorum` with
   `x-delivery-limit` and `x-dead-letter-exchange`; `rudix_celery_queue_depth` reports the new
   names and `rudix.dead_letter`; run the poison-message check in plan section 8.

Rollback to classic: set `CELERY_QUEUE_TYPE=classic` and the previous queue names (or unset
them), deploy, and drain the quorum queues the same way with a temporary worker started with
the quorum environment (`CELERY_QUEUE_TYPE=quorum` and the `.q` names). Messages still in
`rudix.dead_letter` stay there; drain them first with that worker plus
`WORKER_CONSUME_DEAD_LETTER=true`, or leave the queue for later. `FailedJob` rows already
written are kept.

Failure modes:

| Symptom | Cause | Recovery |
|---|---|---|
| `RudixDeadLetterQueueNotEmpty` | `worker-default` not running, not in quorum mode, or `dead_letter.persist_failed` | Start or fix `worker-default` (`WORKER_CONSUME_DEAD_LETTER=true`, `CELERY_QUEUE_TYPE=quorum`); check the database. |
| `FailedJob` rows with `delivery_limit_exceeded` | A task crashed its worker `CELERY_DELIVERY_LIMIT` times | Find the cause in worker logs for the task id (OOM kill, segfault in a parser); fix, then retry from the dashboard. |
| Worker exits at start with `hard time limits must be below ...` | A hard limit is not below the consumer timeout | Lower the limit or raise `consumer_timeout` and `CELERY_BROKER_CONSUMER_TIMEOUT_SECONDS` together. |
| Many `task_soft_time_limit` failures on one stage | Documents larger than the limit allows | Raise that task's limit (within the consumer timeout) or `WORKER_POOL_INGEST_CONCURRENCY` down to free CPU. |
| `PRECONDITION_FAILED - inequivalent arg 'x-queue-type'` in worker logs | `CELERY_QUEUE_TYPE=quorum` with an existing classic queue name | Use new names (step 1); never reuse a classic name for quorum. |
| `RudixCeleryQueueWaitHigh` on one queue | The pool for that queue is saturated or down | Scale that pool; check `inspect active -d <pool>@<host>`. |

Not verified in this repository (no broker in CI): real dead-lettering, `consumer_timeout`,
child recycling, and the load test that an evaluation does not delay uploads. They are the
manual checks in [plan section 8](./roadmap/V0_6_0_IMPLEMENTATION_PLAN.md#8-manual-steps-staging-and-production).

## Reindex and alias swap

R06-08. Use this to change the embedding model or dimension, or to rebuild the vector
index (for example after a tuning change), without stopping search. Every command runs from
`backend/` with the production settings and `DATABASE_MAINTENANCE_URL` set to the BYPASSRLS
role (the build walks every organisation). Output is one JSON line per command.

One-time adoption (no data copy):

1. Set `QDRANT_COLLECTION_ALIAS` (a name no collection has, for example
   `documents_live`) on the API and the workers; restart. Nothing changes yet: until
   adoption, alias mode behaves like legacy mode.
2. `python scripts/vector_index.py adopt` registers `QDRANT_COLLECTION` as generation 1
   (`active`) and creates the alias. Pass `--embedding-model` if the collection was built
   with another model than `OPENAI_EMBEDDING_MODEL`. Adopt before changing the model.

Model change, step by step:

1. Set the new `OPENAI_EMBEDDING_MODEL` and `QDRANT_VECTOR_SIZE` and restart. The startup
   reconcile logs `vector_index.embedding_model_differs` and registers a `building`
   generation with its own collection (`vector_index.generation.registered`); queries keep
   the active generation's model. (Or run `python scripts/vector_index.py plan` first to see
   what would be created, then `build`, which registers it.)
2. From now on new and reindexed documents are written to both generations.
3. `python scripts/vector_index.py build --enqueue` queues `vector_index.build` on
   `CELERY_QUEUE_DOCUMENTS_REINDEX`; it re-enqueues itself every
   `VECTOR_INDEX_BUILD_MAX_PAGES_PER_TASK` pages of `VECTOR_INDEX_BUILD_BATCH_DOCUMENTS`.
   Without `--enqueue` the CLI runs the build inline. A killed build resumes from its
   cursor: run the same command again. Follow `status`, the admin page
   (`/admin/vector-index`), or `rudix_reindex_progress`.
4. When the walk finishes the build verifies the generation: `verifying` means the point
   count matches the expected chunk rows; `failed` with `point_count_mismatch` or
   `documents_missing` means run `build` again (it restarts the walk, skipping documents
   already recorded) and check `vector_index.dual_write_failed` logs.
5. `python scripts/vector_index.py swap` shows the plan; `swap --yes` verifies again and
   moves the alias in one `update_collection_aliases` call. The old generation becomes
   `retired` for `QDRANT_RETIRED_GRACE_HOURS` (168). Processes switch their query model
   within `VECTOR_INDEX_REGISTRY_CACHE_SECONDS`.

Rollback:

- `python scripts/vector_index.py rollback --yes` points the alias back at the newest
  retired generation and retires the current one. Set `OPENAI_EMBEDDING_MODEL` and
  `QDRANT_VECTOR_SIZE` back too, or the next start reports `pending` against the retired
  generation instead of registering a new one.
- A retired generation receives no writes. Documents indexed or reindexed after the swap
  are missing or stale in it (deletes do reach it): reindex them after a rollback
  (those indexed after the swap time).

Organization embedding switches (1.1.0, R11-08). An owner's
`PUT /admin/vector-index/embedding` queues `vector_index.org_build` (organization and
generation ids) on `CELERY_QUEUE_DOCUMENTS_REINDEX`; it re-enqueues itself every
`VECTOR_INDEX_BUILD_MAX_PAGES_PER_TASK` pages and, once no indexed document of the
organization is missing, activates the generation and schedules `vector_index.org_purge`
after `VECTOR_INDEX_REGISTRY_CACHE_SECONDS`; the purge task first re-embeds documents a
stale ingestion worker wrote only to the old index (`vector_index.org.reconciled`), and it
keeps the old points while any indexed document is still missing from the new generation
(`vector_index.org.purge_held`; check `vector_index.org_reconcile.failed` for the cause).
The old points go after `ORG_EMBEDDING_RETIRE_GRACE_SECONDS` (it must be at least
`VECTOR_INDEX_REGISTRY_CACHE_SECONDS`, or settings validation fails at startup: processes
cache the organization's index state that long). A stuck switch: check the reindex workers and the
failed-job rows of `vector_index.org_build` (a document whose point count never matches,
an embedding call that ran out of its own retries, and Qdrant 5xx, 429, and transport errors
are retried as transient; a dimension mismatch, a permanent embedding error, and other Qdrant
4xx answers are not). When retries run out, or the error is permanent (for example the
organization's key was revoked), the task logs `vector_index.org_build.failed`, marks the
generation `failed` (`error_code` `build_incomplete` or `embedding_failed`), and schedules
the purge of the points it wrote; fix the cause and have the owner choose the model again.
Rerunning the task is safe (documents already recorded are skipped).
`vector_index.org_purge` reschedules itself until nothing waits for a grace period.
The organization switch is independent of the platform alias above; organizations with
their own active generation are not walked or counted by `vector_index.build`.

Grace period and drop:

- `python scripts/vector_index.py drop-retired` lists retired generations whose
  `retire_after` has passed; `--yes` deletes their collections (state `dropped`). The
  active generation and the alias's current target are never dropped; legacy mode refuses.
- The beat entry `vector-index-drop-retired` (daily 04:35 UTC) does the same only with
  `VECTOR_INDEX_AUTO_DROP_RETIRED=true` (default `false`), with the same checks and the
  default ratio.

Guarded drop (R10-02). Dropping a retired generation is optional and cannot be undone: once
its collection is deleted, `rollback` cannot return to it, and the only way back is a
rebuild (`build`) or a Qdrant snapshot restore
([runbooks/BACKUP_AND_RESTORE.md](./runbooks/BACKUP_AND_RESTORE.md),
[runbooks/DR_VECTOR_INDEX_LOSS.md](./runbooks/DR_VECTOR_INDEX_LOSS.md)). Take a snapshot of the
retired collection first if you may need it.

1. Dry run (default): `python scripts/vector_index.py drop-retired [--min-ratio 0.98]`. It
   prints one `decision` line per due generation with every check (`passed`, and counts or
   times only), then the summary line `{"generations": [...], "mode": "DRY RUN"}` listing the
   generations that would be dropped.
2. Drop: the same command with `--yes`. Each due generation is compared with the active one
   again; a generation that fails a check is refused and logged
   (`vector_index.generation.drop_refused` with the failed check names) and the others
   continue. A rerun skips generations already `dropped`.
3. Exit codes: 0 every due generation passed (or none was due), 1 at least one was refused,
   2 an error (for example legacy mode).

| Check | Passes when |
|---|---|
| `active_verified` | An `active` generation exists without `error_code`, and either its recorded verify counts match (`indexed_points` = `expected_points`) or a live comparison does now: the exact point count of the active index versions equals the embeddable chunk rows. Adopted generations were never verified by `build`, so the live comparison covers them. |
| `point_ratio` | The active collection's exact point count is at least `--min-ratio` (default 0.98) of the retired generation's count: its current collection count, or its last recorded `indexed_points` when the collection is already gone. |
| `active_fresh` | The active generation's last write or verification (newest of `activated_at`, `updated_at`, and its documents' `indexed_at`) is at or after the retired generation's retire time (`retire_after` minus `QDRANT_RETIRED_GRACE_HOURS`). If the grace setting changed since the swap, this derived time moves with it. |

A refusal means: do not lower `--min-ratio` to get past it before knowing why. A low ratio
usually means documents are missing from the active generation (run `build` or check
`vector_index.dual_write_failed`); an unverified active generation needs its counts to
match first.

Staging procedure (plan section 8 item 4): adopt the alias, run a model change end to end
(build, verify, swap) under chat load and confirm no failed queries, roll back once, swap
again, and drop the retired collection after the grace period (set a short
`QDRANT_RETIRED_GRACE_HOURS` on staging). Run the accuracy gate before and after the swap.
No staging run has been recorded yet.

Known limits:

- Tokens spent on a document whose build transaction did not commit (killed worker) are
  not recorded as usage; the rerun reuses the vectors already in the target and records no
  second event.
- While a building generation uses another model, every new document is embedded twice
  (once per model) and both are billed.
- Queries in flight when a process refreshes its registry after a swap or rollback are
  searched in the collection whose dimension matches their vector
  (`vector_index.query.dimension_fallback`). With equal dimensions they search the new
  collection with the old model's vector once: no error, weaker ranking for those queries.
- No single-flight lock guards `vector_index.build`: do not run the CLI build inline while
  a queued build runs. Two builders write the same point ids (no duplicate points); when
  both reach the same document, the second fails on the unique generation row (its usage
  event rolls back with it), after spending the embedding tokens. Rerun the failed one.
- A `failed` generation gets no dual writes and is not dropped by `drop-retired`; rerun
  `build` (documents reindexed meanwhile lost their row and are written again) or leave it.
  Points of documents that are not `indexed` (failed or still processing) written by a dual
  write count in verify: reprocess or delete such documents, then verify again.
- Once `drop-retired` has deleted the original `QDRANT_COLLECTION` (generation 1), legacy
  mode (unsetting `QDRANT_COLLECTION_ALIAS`) would start from an empty collection: keep the
  alias set.


## Agent workers (R06-13)

`AGENT_RUN_EXECUTION` selects where `POST /agent/runs` executes a run. `inline` (the
default) keeps the 0.5.0 behaviour: the request runs the whole plan. `worker` stores the run
as `queued` with `request_snapshot` and an outbox row for `agents.run.execute`, and returns
`201` at once. The tasks run on `CELERY_QUEUE_AGENTS` (default `default`, consumed by the
`default` pool and the single dev worker).

### Lease and resume

| Step | What happens |
|---|---|
| Take the lease | One conditional `UPDATE`: `queued`, or `running` with an expired `lease_expires_at`, or the same `lease_owner` (a redelivered message keeps its task id). Sets `running`, `lease_owner` = task id, `lease_expires_at` = now + `AGENT_RUN_LEASE_SECONDS` (300). |
| Rebuild the principal | Active user, current membership and role in the run's organisation, every planned tool's `required_roles`. Otherwise the run fails with `principal_revoked`. |
| Run or resume | A run without its planning step (sequence 0) is planned; otherwise it resumes at the first sequence without a completed step, replaying the completed ones into the runtime state (they are never executed again). |
| Per step | Commit and renew the lease when the step row is running, after the tool call returns, and when the step ends. A finished side-effect call is reused by its idempotency key on resume. |
| Exit | The lease is cleared; the run is `completed`, `failed`, `cancelled`, or `waiting_approval`. A lost lease (renewal found another owner) stops the task without further writes. |

Approval: approving a `waiting_approval` run moves it to `queued` and writes an outbox row
for `agents.run.resume` (dedupe key: the approval id). The resume task adds the approval to
the snapshot's `approval_ids` and continues like `agents.run.execute`. Rejected and expired
approvals fail the run as in 0.5.0. A run submitted inline stores its `request_snapshot` when
it pauses for an approval, so the same task continues it; with `inline` too, the pool that
consumes `CELERY_QUEUE_AGENTS` must run. Other inline runs are never picked up by a worker.

### Reaper

Beat task `agents.runs.reap` (every `AGENT_RUN_REAP_INTERVAL_SECONDS`, 60) reads up to
`AGENT_RUN_REAP_BATCH_SIZE` running runs with an expired lease (`FOR UPDATE SKIP LOCKED`,
maintenance session). Below `AGENT_RUN_MAX_RESUMES` (3) it sets `queued`, `resume_count + 1`
and writes an outbox row (dedupe key `agents.run.execute:<run>:resume:<n>`); at the limit it
fails the run with `worker_lost`. Inline runs never hold a lease and are never reaped.

### Turning it on

1. Deploy the release with `AGENT_RUN_EXECUTION=inline` (no change).
2. Make sure the `default` pool (or the queue named by `CELERY_QUEUE_AGENTS`) runs, beat runs
   (`outbox.relay`, `agents.runs.reap`), and Redis is reachable from API and workers (stream).
3. Set `AGENT_RUN_EXECUTION=worker` on the API and the workers, restart. Clients already poll
   `GET /agent/runs/{run_id}` and render `queued`; the stream endpoint works in both modes.
4. Rollback: set `inline` again. Runs already queued stay queued until a worker runs them,
   so keep the workers running until `SELECT count(*) FROM agent_runs WHERE status IN
   ('queued', 'running') AND request_snapshot IS NOT NULL` is 0.

### Failure modes

| Symptom | Cause | Recovery |
|---|---|---|
| Runs stay `queued` | No worker consumes `CELERY_QUEUE_AGENTS`, or the outbox row is pending | Start the pool; check `outbox_messages` for `agents.run.execute` rows and `outbox.relay` logs. |
| Runs fail with `worker_lost` | The task died `AGENT_RUN_MAX_RESUMES` times (time limit, OOM) | Check worker logs for the run id; raise the task time limit (`CELERY_TASK_TIME_LIMITS`, below the consumer timeout) if steps are slow. |
| Runs fail with `principal_revoked` | The user was removed, deactivated, or downgraded before the task ran | Expected; the user (or an admin) starts a new run. |
| A run fails with `run_not_resumable` after its approval | An earlier release paused it inline without storing its request, or the approval names no tool | Start the run again. |
| Stream clients only get updates every second | Redis unavailable (`agent.stream.redis_fallback`) or `publish_failed` | Fix Redis; the database fallback keeps the stream correct meanwhile. |

Not verified here (no broker or Redis in CI): a real worker restart mid-run and live Redis
pub/sub. They are staging checks in plan section 8; the tests use eager Celery and the
in-memory Redis fake.

## Evaluation isolation (R06-12)

Evaluation runs (`evaluations.run`) and safety evaluations (`safety_evals.run`) route to
`CELERY_QUEUE_EVALUATIONS` (default `evaluations`), which the `eval` worker pool consumes
(`python -m app.workers.pools eval`, `worker-eval` in the staging and production compose
files). The single development worker consumes it too.

### Settings

| Setting | Default | Effect |
|---|---|---|
| `QDRANT_EVALUATION_COLLECTION` | unset | Unset: chunking-comparison vectors go to the production collection under `eval-` index versions, as before 0.6.0. Set: re-ingest, eval retrieval and cleanup use this collection only. Must differ from `QDRANT_COLLECTION` and `QDRANT_COLLECTION_ALIAS` (checked at startup). |
| `EVALUATION_MAX_CONCURRENT_QUESTIONS` | `1` | Questions of one target evaluated at the same time (1 to 32), LLM judge included. `1` is the previous sequential behaviour. |

### Evaluation collection

- Created on the first chunking-comparison target that needs it, with the active
  generation's vector size and distance (the collection behind the alias, or
  `QDRANT_COLLECTION`) and the production payload indexes, `organization_id` as tenant
  index. Points carry the production payload, so every search and delete is filtered by
  organisation, document and index version.
- Its existence is checked before every chunking-comparison target, so a collection an
  operator dropped while workers run is re-created on the next target without a restart.
- Re-ingest embeds with the ingestion embedding model (`OPENAI_EMBEDDING_MODEL`), and eval
  retrieval embeds questions with that same model, also in alias mode where the active
  generation may use another model of the same dimension.
- If its vector size differs from the active generation, or the active generation differs
  from `QDRANT_VECTOR_SIZE` (a model change is building), re-ingest fails with
  `EvaluationCollectionMismatchError` and the run fails after cleanup. After the swap, drop
  the evaluation collection (it only holds transient eval versions); it is recreated on the
  next run.
- Cleanup deletes each target's eval version from the evaluation collection at the end of
  the target; eval chunk rows stay in `document_chunks` and are deleted as before.
- Document deletion (`documents.delete`) also deletes the document's points from the
  evaluation collection.
- `scripts/purge_eval_index_versions.py` scans and purges both collections.

### Turning it on

1. Deploy with the setting unset (no change).
2. Set `QDRANT_EVALUATION_COLLECTION` (for example `rudix_eval_vectors`) on the API and every
   worker, restart. New chunking comparisons write there; nothing has to be migrated.
3. Run `scripts/purge_eval_index_versions.py` (dry run, then `--apply`) to remove legacy eval
   points left in the production collection.
4. Rollback: unset the setting and restart. Points left in the evaluation collection are
   invisible to chat; delete the collection once no run is queued or running.

### Concurrency

Raise `EVALUATION_MAX_CONCURRENT_QUESTIONS` step by step while watching
`rudix_evaluation_questions_in_flight`, provider rate-limit errors, and chat latency. The
bound applies per target and per worker process, so the provider sees up to
`bound x eval pool concurrency` questions. "No measurable change in chat or ingestion
latency during a full evaluation run" is a staging load-test check; it has not been measured.

| Symptom | Cause | Recovery |
|---|---|---|
| Eval vectors still appear in the production collection | Setting not set on the worker that ran the evaluation | Set it on every worker; purge the leftovers with the script. |
| Run fails with `EvaluationCollectionMismatchError` | Vector size changed (model change) | Finish the generation swap, drop the evaluation collection, rerun. |
| Many questions fail with provider rate-limit errors | Bound too high | Lower `EVALUATION_MAX_CONCURRENT_QUESTIONS`. |

## Evaluation run engine v2 (1.8.0, R18-02)

Behind the F159 flag `evaluation_run_engine_v2` (env `FEATURE_ENABLE_EVALUATION_RUN_ENGINE_V2`,
organization override over the environment default, default off). A run keeps the engine it
started on (`config.run_engine`, written by the first delivery of the queued run), so flipping
the flag never moves a run in flight. Agent-task datasets stay on the single task path until
R18-03. With the flag off nothing changes: one task per run, `_clear_stale_results` on retry.

### How a run proceeds

The entry point is still the task `evaluations.run` (queue `CELERY_QUEUE_EVALUATIONS`).

1. Start: a queued run moves to `running` (conditional update). If the organization already has
   `EVALUATION_MAX_CONCURRENT_RUNS_PER_ORG` runs in `running` or `cancelling`, the run stays
   `queued` and the task re-enqueues itself after `EVALUATION_RUN_DEFER_SECONDS` (a soft limit:
   two runs starting at the same instant can both pass). A deferral writes the run heartbeat, so
   a waiting run is not stuck and keeps one chain. Runs without a heartbeat inside
   `EVALUATION_ACTIVE_RUN_WINDOW_SECONDS` (for example a dead run of the single task engine) do
   not count toward the limit.
2. Plan (once): pins the latest dataset version when versions exist (`dataset_version_id`),
   otherwise records what the run measures in `config.engine_state.pinned`; creates one
   `evaluation_run_items` row per target and question (re-planning creates nothing twice); fails
   the run with `too_many_items` above `EVALUATION_MAX_ITEMS_PER_RUN`. The cost estimate is a
   count of items until R18-08.
3. Work: per target, prepare the corpus, then claim `EVALUATION_BATCH_SIZE` pending items at a
   time with one conditional update (`status = 'pending'` to `running`, `SKIP LOCKED` on
   PostgreSQL), evaluate them (`EVALUATION_RUN_MAX_CONCURRENT_ITEMS` at once) and write each
   result as an upsert keyed by the item. A delivery stops after
   `EVALUATION_BATCH_TIME_BUDGET_SECONDS` and enqueues the next one. Budget and error rate are
   checked after every item. The evaluation index of a target is prepared once and kept for the
   whole run; it is removed when the run finalizes, fails, is cancelled or is failed by
   recovery (the purge service stays the safety net). The deadline is checked before the next
   target is prepared.
4. Finalize: when no item is pending or running, the summary is built from the stored items
   and the status moves once (`running` or `cancelling` to its final status); only the winner
   audits and notifies.

Items: transient provider errors (rate limit, timeout, overload) retry in place with backoff
and jitter up to `EVALUATION_ITEM_MAX_ATTEMPTS`; anything else errors the item with a safe
code (`item_failed`, `provider_blocked`, `context_too_long`, ...), never the provider message.

Final status and `outcome`: all items scored without error is `completed` / `passed`; some
errors is `completed` / `completed_with_errors`; an error share above `EVALUATION_MAX_ERROR_RATE`
(checked during the run once `EVALUATION_ERROR_RATE_MIN_ITEMS` items finished, and at the end)
or no scored item is `failed` / `failed`; a reached `EVALUATION_MAX_RUN_COST_USD` or
`EVALUATION_MAX_RUN_TOKENS` is `failed` / `budget_exceeded`; a cancel is `cancelled`. Pending
items of a stopped run become `skipped`.

### Run lease and submitter

- One delivery works a run at a time. The lease (`config.engine_state.lease`, owner token plus
  expiry, taken and renewed under a row lock) lasts `EVALUATION_RUN_LEASE_SECONDS` and is renewed
  in the background every third of it, also during corpus preparation and long retries. A delivery
  that does not get the lease returns `busy` and does not re-enqueue; a delivery that loses it
  stops without touching items or the index. Recovery only takes a run over when the lease
  has expired (checked again under the row lock). A slice that ends on its time budget releases
  the lease before it enqueues the next one. A delivery that finds the lease held (for example
  the redelivery after a worker kill, while the dead worker's lease is still live) re-enqueues
  itself with a countdown of the remaining lease time (at most the lease length), so the run is
  never left with nothing queued; a finished run is not re-enqueued. Progress resets the
  recovery counter.
- The keeper runs on the worker's event loop, so blocking calls are always run in a thread
  (items, retrieval) and `EVALUATION_RUN_LEASE_SECONDS` must exceed twice `REQUEST_TIMEOUT_SECONDS`
  (checked at startup). A delivery that lost the lease during corpus preparation stops and does
  not delete the index. A task out of time (soft limit) stops renewing.
- Items carry the claim token `attempt`: a result or status write from a delivery whose claim
  was released and re-taken matches no row.
- The submitting user and request id are stored when the run is planned and reused by every
  slice and by recovery. A `chat` pipeline run without a stored user fails with `principal_missing`
  instead of running as a synthetic admin.
- `config.run_engine` is written only for v2; with the flag off no marker is written.

### Resume, cancel, stuck runs

- Resume: a redelivered or retried task continues with the pending items; nothing is deleted. An
  infrastructure error inside a batch returns the unfinished items to `pending` and retries
  the task. If the worker is killed, its `running` items are released when the next delivery
  or the recovery task sees no heartbeat for `EVALUATION_STUCK_RUN_THRESHOLD_SECONDS`.
- Cancel: `cancel_requested_at` is checked between items (service function
  `RunControlRepository.request_cancel`; the API route is R18-09). A queued run is cancelled
  at once; a running run becomes `cancelling`, running items finish, pending items are skipped.
- Recovery: the beat task `evaluations.runs.recover` (every
  `EVALUATION_STUCK_RUN_CHECK_INTERVAL_SECONDS`, default queue) re-enqueues v2 runs whose
  heartbeat (else last update) is older than the threshold and releases their running items
  (items out of attempts error as `worker_lost`). After `EVALUATION_STUCK_RUN_MAX_RECOVERIES`
  it fails the run with `worker_lost`. Batches, items and the run heartbeat write
  `heartbeat_at`.

### Settings

| Variable | Default | Meaning |
|---|---|---|
| `FEATURE_ENABLE_EVALUATION_RUN_ENGINE_V2` | `false` | Flag default (organization override wins) |
| `EVALUATION_ITEM_MAX_ATTEMPTS` | `3` | Tries per item for transient errors |
| `EVALUATION_ITEM_RETRY_BASE_SECONDS` / `_MAX_SECONDS` | `2` / `60` | Backoff base and cap (jitter up to 25% on top) |
| `EVALUATION_RUN_MAX_CONCURRENT_ITEMS` | `1` | Items of one run at once |
| `EVALUATION_MAX_CONCURRENT_RUNS_PER_ORG` | `2` | Running runs per organization |
| `EVALUATION_RUN_DEFER_SECONDS` | `30` | Wait before a deferred run retries |
| `EVALUATION_RUN_LEASE_SECONDS` | `120` | Run lease length (renewed every third) |
| `EVALUATION_ACTIVE_RUN_WINDOW_SECONDS` | `3600` | A run counts toward the org limit while its heartbeat is this recent |
| `EVALUATION_SEED`, `EVALUATION_MAX_TRIALS` | `20260101`, `10` | Base seed of evaluation items (trial n uses base + n); most trials per item |
| `EVALUATION_METRICS_K` | `5` | Cut-off k of hit rate, recall, precision and nDCG at k |
| `EVALUATION_BOOTSTRAP_RESAMPLES`, `EVALUATION_CONFIDENCE_LEVEL` | `1000`, `0.95` | Bootstrap intervals of the run summary (resamples 100 to 5000) |
| `EVALUATION_BOOTSTRAP_GROUP_RESAMPLES`, `EVALUATION_BOOTSTRAP_MAX_WORK` | `200`, `10000000` | Resamples of breakdown groups; scopes with more questions x resamples than this get no intervals |
| `EVALUATION_BOOTSTRAP_SEED` | `1801` | Fixed seed of the intervals (recorded in the summary, so a rebuilt summary is identical) |
| `EVALUATION_CLAIM_SUPPORT_THRESHOLD` | `0.6` | Word overlap that makes an answer sentence supported by the selected chunks |
| `EVALUATION_MAX_ITEMS_PER_RUN` | `5000` | Fail above this many items |
| `EVALUATION_MAX_RUN_COST_USD`, `EVALUATION_MAX_RUN_TOKENS` | unset | Budget; unset is none |
| `EVALUATION_MAX_ERROR_RATE`, `EVALUATION_ERROR_RATE_MIN_ITEMS` | `0.5`, `20` | Error rate limit and its early-check sample |
| `EVALUATION_BATCH_SIZE`, `EVALUATION_BATCH_TIME_BUDGET_SECONDS` | `10`, `600` | Claim size; slice length (keep well below the 1500 s soft limit) |
| `EVALUATION_STUCK_RUN_THRESHOLD_SECONDS`, `_CHECK_INTERVAL_SECONDS`, `_MAX_RECOVERIES` | `900`, `120`, `3` | Recovery task |

Rollback: unset the flag. Runs on v2 finish on v2; new runs use the single task path. Rows
written by v2 (items, results with `run_item_id`) are valid for the old readers.
