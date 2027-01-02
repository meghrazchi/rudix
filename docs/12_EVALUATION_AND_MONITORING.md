# 12 - Evaluation and Monitoring

## Why evaluation matters

A RAG system can fail in several ways:

1. Retrieval returns wrong chunks.
2. Retrieval returns incomplete context.
3. The LLM ignores context.
4. The answer is unsupported.
5. The citations are wrong.
6. The system answers when it should say "not found".
7. Latency or cost is too high.

Evaluation should test each part separately.

## Evaluation architecture

```mermaid
flowchart TD
    TestSet[Evaluation Test Set] --> Runner[Evaluation Runner]
    Runner --> QueryPipeline[Run Query Pipeline]
    QueryPipeline --> Retrieved[Retrieved Chunks]
    QueryPipeline --> Answer[Generated Answer]
    QueryPipeline --> Citations[Citations]

    Retrieved --> RetrievalMetrics[Retrieval Metrics]
    Answer --> AnswerMetrics[Answer Metrics]
    Citations --> CitationMetrics[Citation Metrics]

    Answer --> Judge[LLM / RAGAS Judge]
    Retrieved --> Judge
    Judge --> Faithfulness[Faithfulness Score]
    Judge --> Relevance[Answer Relevance Score]

    RetrievalMetrics --> Report[Evaluation Report]
    AnswerMetrics --> Report
    CitationMetrics --> Report
    Faithfulness --> Report
    Relevance --> Report

    Report --> DB[(PostgreSQL)]
    DB --> Dashboard[Next.js Evaluation Dashboard]
```

## Evaluation dataset format

```json
[
  {
    "question": "How many paid leave days are available?",
    "expected_answer": "20 paid leave days",
    "expected_document_id": "uuid",
    "expected_filename": "employee_policy.pdf",
    "expected_page_number": 4,
    "tags": ["hr", "leave"]
  }
]
```

## Metrics

### Retrieval hit rate

Checks whether expected document/page appears in top-k.

```text
hit = expected_source in retrieved_sources
```

### Context precision

Measures whether retrieved chunks are relevant.

### Context recall

Measures whether enough relevant context was retrieved.

### Faithfulness

Checks whether the generated answer is supported by retrieved context.

### Answer relevance

Checks whether the answer addresses the user question.

### Citation accuracy

Checks whether cited chunks support the answer.

### Refusal accuracy

Checks whether the system says "not found" when the answer is absent.

### Latency

Track:

```text
embedding latency
Qdrant retrieval latency
reranking latency
LLM latency
total latency
```

### Cost

Track:

```text
embedding tokens
LLM input tokens
LLM output tokens
estimated cost
```

## Custom evaluation example

```python
def retrieval_hit_rate(results, expected_document_id, expected_page_number):
    for item in results:
        if (
            item["document_id"] == expected_document_id
            and item["page_number"] == expected_page_number
        ):
            return 1.0
    return 0.0
```

## RAGAS evaluation

Use RAGAS for:

- Faithfulness.
- Answer relevancy.
- Context precision.
- Context recall.

Keep custom metrics too because production systems need business-specific checks.

## Question path benchmark

```bash
cd backend
PYTHONPATH=. .venv/bin/python scripts/question_path_benchmark.py quality [--unseen]
PYTHONPATH=. .venv/bin/python scripts/question_path_benchmark.py clock --repeat 5 [--steps]
```

`quality` sends 50 hard questions about 132 generated files (codes in long lists, near-identical
files, two files at once, four languages, yearly versions, nothing to find) through the real chat
pipeline and checks which passages reach the prompt. `clock` gives every outside call a fixed
time and prints the wait for the first word and the full answer. SQLite and stand-ins, no network
and no model: it proves order, scope and waiting, not how well a real model embeds or answers.
Results: `docs/roadmap/TOKEN_EFFICIENCY_PLAN.md`, "From the question to the first word".

## Sentence sources measure

```bash
cd backend && PYTHONPATH=. .venv/bin/python scripts/measure_sentence_sources.py held_out
```

Counts how many supported sentences of made-up answers (text, lists, tables, code, six
languages, emoji) get exactly the right numbers. The rules were written on the `dev` set.
`held_out` was used for the check; one rule (a marker loses when only another block supports the
sentence) was added after its first run and did not change its figures.

| 55 sentences, `held_out` | Right | Wrong |
|---|---|---|
| Before, answer without verified claims | 0 (0%) | 0 |
| Before, with verified claims | 19 (35%) | 1 |
| Model writes the markers, or plain numbers | 55 (100%) | 0 |
| Model ignores the rule | 17 (31%) | 0 |
| Model ignores the rule, with verified claims | 30 (55%) | 0 |
| Every third marker is wrong | 44 (80%) | 6 |

The markers in this measure are written by the script. It shows what the server makes of them,
not how often a real model writes them, or writes the right ones.

## Chunking and retrieval benchmark

```bash
cd backend && PYTHONPATH=. .venv/bin/python scripts/rag_precision_benchmark.py --by-kind
```

It chunks 72 generated documents (manuals in six languages, contracts, price tables, slides,
OCR-like scans, chat threads) and asks 294 questions with known answer spans, without network,
provider, or database. It reports whether one chunk holds the whole answer, recall at 1, 3,
and 5, MRR, the tokens of five chunks, chunks cut inside a word, and the page. A hashed bag
of words stands in for the embedding model. `tests/test_rag_precision_benchmark.py` runs a
smaller set as a regression test.

Measured once with a small local model instead of the stand-in
(`intfloat/multilingual-e5-small`, not part of the product), top 5:

| | answer in one chunk | @1 | @5 | MRR | tokens | cut in a word | page right |
|---|---|---|---|---|---|---|---|
| `token_recursive` 700/120 (before) | 0.976 | 0.463 | 0.762 | 0.597 | 3070 | 0.494 | 0.851 |
| `structured` 400/60 with header (default) | 1.000 | 0.833 | 0.986 | 0.905 | 1333 | 0 | 0.969 |

With the stand-in, recall at 5 rises but recall at 1 and MRR fall, so the better ranking
depends on a real embedding model. The documents are synthetic and most questions name the
product that is also in the title, which favours the context header. Answer quality of a
language model was not measured; confirm with an evaluation run on your own documents.

## Evaluation dashboard

Show:

```text
Overall Score
Retrieval Hit Rate
Faithfulness
Citation Accuracy
Average Confidence
Average Latency
Average Cost
Failed Questions
Low-Confidence Questions
Regression Compared to Last Run
Prompt Version Impact
```

Prompt-version impact:

- Evaluation runs store the prompt template version resolved at queue time.
- Prompt template detail views list recent evaluation runs for each version.
- Regression review should compare current published prompt versions against previous published versions on a fixed evaluation set before rollout.

## Monitoring architecture

```mermaid
flowchart TD
    API[FastAPI] --> Logs[Structured Logs]
    Worker[Celery Workers] --> Logs
    API --> Sentry[Sentry Errors]
    Worker --> Sentry
    API --> Langfuse[Langfuse LLM Traces]
    API --> Metrics[Metrics Events]
    Worker --> Metrics
    API -->|/metrics| Prom[Prometheus]
    Worker -->|:9808/metrics| Prom
    Infra[Qdrant / RabbitMQ / SeaweedFS / Postgres / Redis] -->|Exporters| Prom
    Prom --> Grafana[Grafana Dashboards & Alertmanager]
    Metrics --> DB[(PostgreSQL usage_events)]
    Logs --> LogStore[Log Storage]
    Sentry --> Alerts[Alerts]
    DB --> Dashboard[Admin Dashboard]
```

Observability layers in Rudix:

- **Structured logs (`structlog`)**: JSON/console request, worker, and domain event logs with automatic secret redaction.
- **Sentry**: Exception and performance trace capture across API, Celery workers, and frontend (`NEXT_PUBLIC_SENTRY_DSN`).
- **Langfuse**: Optional self-hosted LLM/RAG trace inspection with input/output redaction and sampling ([18_LANGFUSE_OBSERVABILITY.md](./18_LANGFUSE_OBSERVABILITY.md)).
- **PostgreSQL `usage_events` & `audit_logs`**: Tenant-isolated operational analytics exposed via `GET /api/v1/admin/observability` and `GET /api/v1/admin/provider-observability`.
- **Prometheus & Grafana**: Real-time time-series RED metrics, RAG stage latency histograms, Celery worker metrics, exporters, and 5 pre-provisioned Grafana dashboards ([25_PROMETHEUS_GRAFANA_OBSERVABILITY_PLAN.md](./25_PROMETHEUS_GRAFANA_OBSERVABILITY_PLAN.md) and [`infra/observability/README.md`](../infra/observability/README.md)). Zero-config defaults allow local startup via `make up-observability` without requiring manual variable configuration.

## Structured logging events

## Base structured log schema

All API and worker logs should follow the same base schema:

```json
{
  "event": "api.request | task.start | task.success | task.retry | task.failure | domain_event_name",
  "timestamp": "ISO-8601 UTC",
  "level": "debug|info|warning|error|critical",
  "logger": "api.access | api.exception | worker.tasks | events.*",
  "request_id": "optional request correlation id",
  "user_id": "optional user id",
  "organization_id": "optional organization id",
  "document_id": "optional document id",
  "job_id": "optional job/evaluation/task id",
  "endpoint": "optional HTTP path",
  "status_code": "optional HTTP or task status",
  "latency_ms": "optional request/task duration",
  "error": "optional short error name/message",
  "exception": "optional stack trace for exceptions"
}
```

Notes:

- `request_id` should be echoed as `X-Request-ID` in API responses.
- `latency_ms` is always emitted for API access logs.
- Secret values must be redacted (API keys, tokens, passwords, secrets).

### document_uploaded

```json
{
  "event": "document_uploaded",
  "document_id": "uuid",
  "organization_id": "uuid",
  "filename": "policy.pdf",
  "file_type": "pdf",
  "size_bytes": 1234567
}
```

### document_indexed

```json
{
  "event": "document_indexed",
  "document_id": "uuid",
  "organization_id": "uuid",
  "page_count": 24,
  "chunk_count": 92,
  "duration_ms": 18400
}
```

### document_processing_reaped

Emitted by the `documents.reap_stale` beat task as `document.processing.reaped` (re-queued),
`document.processing.reap_exhausted` (marked `failed` with `PROCESSING_STALLED`), or
`document.processing.reap_enqueue_failed` (broker error; retried after the next stale window).
No document text is logged.

```json
{
  "event": "document.processing.reaped",
  "document_id": "uuid",
  "organization_id": "uuid",
  "outcome": "requeued",
  "reap_count": 1
}
```

### query_answered

```json
{
  "event": "query_answered",
  "organization_id": "uuid",
  "chat_session_id": "uuid",
  "message_id": "uuid",
  "top_similarity": 0.91,
  "confidence_score": 0.87,
  "latency_ms": 1450,
  "model_name": "gpt-5.4-mini"
}
```

### evaluation_completed

```json
{
  "event": "evaluation_completed",
  "evaluation_run_id": "uuid",
  "retrieval_hit_rate": 0.86,
  "faithfulness": 0.82,
  "citation_accuracy": 0.79,
  "average_latency_ms": 1520
}
```

## Sentry alerts

Create alerts for:

- API error rate above threshold.
- Celery task failure spike.
- LLM API failures.
- Qdrant connection errors.
- Object storage upload failures.
- Database connection pool exhaustion.
- High latency.
- High cost.

## Frontend observability notes

- Frontend monitoring is opt-in via `NEXT_PUBLIC_SENTRY_DSN`.
- When enabled, the UI emits sanitized breadcrumbs for:
  - document upload/delete/re-index actions
  - chat question submissions
  - evaluation run requests
  - pipeline graph loads
  - admin data views
- Route-level rendering errors are captured with safe context, including request/trace IDs when available from backend error responses.
- Redaction rules remove secrets and high-risk content fields (tokens, passwords, prompt/question/answer/content text) before transport.
- If DSN is not configured, monitoring calls are no-op and do not affect user flows.
- Sentry SDK switch (0.9.0, R07-11): the default client is now the official `@sentry/browser`
  (`NEXT_PUBLIC_SENTRY_CLIENT=sdk`), loaded on demand only when the DSN is set, so no route's
  first load carries a Sentry client any more (the hand-rolled client moved out of the first
  load too). It sends errors only: `tracesSampleRate` 0, no Replay, no performance or automatic
  breadcrumb integrations (inbound filters, function-to-string, linked errors, dedupe, global
  handlers), no automatic user, cookie, header, body, or query collection. Error sampling still
  uses `NEXT_PUBLIC_SENTRY_ERROR_SAMPLE_RATE`; `environment` and `release` come from
  `NEXT_PUBLIC_SENTRY_ENVIRONMENT` and `NEXT_PUBLIC_SENTRY_RELEASE`. Events can go through a
  same-origin tunnel (`NEXT_PUBLIC_SENTRY_TUNNEL`, docs/11 "Security headers"). Set
  `NEXT_PUBLIC_SENTRY_CLIENT=legacy` to return to the old client (deprecated `0.9.0`, kept in
  `1.0.0`, removal `1.1.0`). Event grouping differs between the clients, so expect new issues in Sentry after
  the switch. Source maps are not uploaded by the build; uploading them needs a Sentry auth
  token and is an operator step.

## Production SLOs

Suggested targets:

| Metric                    | Target            |
| ------------------------- | ----------------- |
| API availability          | 99.5%+            |
| Chat p95 latency          | < 5 seconds       |
| Document indexing success | > 98%             |
| Retrieval hit rate        | > 85% on eval set |
| Citation accuracy         | > 80%             |
| Failed task rate          | < 2%              |
| Not-found correctness     | > 90%             |

## Evaluation index cleanup

Chunking comparison runs re-ingest the corpus under `eval-<run hex10>-<n>` index
versions in the shared Qdrant collection and `document_chunks` table. Production
retrieval never serves these versions (see `docs/03_RAG_WORKFLOW.md`, Index version
filter), but they must still be removed:

- The evaluation worker cleans up each target's eval version in a `finally` block,
  so cleanup also runs when re-ingest or scoring fails partway. It deletes the
  target's Qdrant points and chunk rows for each corpus document. Live-index targets
  (`DOCUMENT_INDEX_VERSION`) are never cleaned up.
- Cleanup never fails the run. `metrics_summary["eval_index_cleanup"]` holds one entry
  per eval target: `index_version`, `documents_attempted`, `chunks_deleted`,
  `qdrant_failures` and `chunk_failures`, or `index_version` and `error` (exception
  class name) when the cleanup call itself failed.
- Logs: `evaluation.index_cleanup.completed` (counts only), and
  `evaluation.index_cleanup.qdrant_failed` / `evaluation.index_cleanup.chunks_failed`
  per document. Metric: `rudix_eval_index_cleanup_failures_total{store}` with
  `store` set to `qdrant` or `postgres`.
- 0.6.0 (R06-12): with `QDRANT_EVALUATION_COLLECTION` set, eval vectors are written to
  and deleted from that collection only, with the same organisation, document and index
  version filter; the production collection receives no eval writes. A missing
  evaluation collection counts as nothing to delete, not as a `qdrant` failure. Eval
  chunk rows stay in `document_chunks` and are cleaned up as before.

### Purging legacy eval versions

Runs from before 0.2.0, and runs whose cleanup failed, leave eval versions behind.
`backend/scripts/purge_eval_index_versions.py` reports and purges them:

```bash
cd backend
.venv/bin/python scripts/purge_eval_index_versions.py              # dry run (default)
.venv/bin/python scripts/purge_eval_index_versions.py --apply      # delete eval versions
.venv/bin/python scripts/purge_eval_index_versions.py --organization-id <uuid> --batch-size 256
```

- It prints counts per organization and index version for chunk rows and Qdrant
  points, never text.
- It skips eval versions that belong to a queued or running evaluation run.
- It never deletes non-eval versions. Non-eval versions outside the active set are
  reported as `inactive: hidden from retrieval`, and the script exits with code `2`
  when any exist. Otherwise it exits with `0`.
- With `QDRANT_EVALUATION_COLLECTION` set it scans that collection as well as
  `QDRANT_COLLECTION` (legacy eval points stay there until purged) and deletes each eval
  point from the collection it was found in. A missing evaluation collection is empty.

### Required pre-deploy check for 0.2.0

Run this on staging and on production before deploying 0.2.0. It cannot be run from
a development checkout:

1. `SELECT index_version, count(*) FROM document_chunks GROUP BY 1 ORDER BY 1;`
2. Run the purge script as a dry run.
3. If a non-eval version other than `DOCUMENT_INDEX_VERSION` is reported, add it to
   `DOCUMENT_ACTIVE_INDEX_VERSIONS` or reindex those documents before deploying.
   Otherwise their documents stop returning chunks.
4. Record the counts in the merge request.

## Load testing and performance baseline

The Locust harness in `ci/load/` (`R03-09`) drives five scenarios against the integration
stack with the LLM stub overlay: streaming chat over WebSocket, `POST /api/v1/chat`, the
paginated document list, upload-to-indexed ingestion, and the admin usage and observability
dashboards. `ci/load/README.md` gives the stack, the seeded account, the artificial LLM
latency (`STUB_LLM_LATENCY_MS`), and the exact command lines. Results go into
`docs/roadmap/V0_3_0_LOAD_BASELINE.md` through `ci/load/report.py`. That document is a
template marked "not yet measured" until a run is recorded.

Database metrics used by the baseline, exposed on `/metrics` when `METRICS_ENABLED=true`:

| Metric | Type | Labels | Meaning |
|---|---|---|---|
| `rudix_db_queries_per_request` | Histogram (buckets 1, 2, 5, 10, 20, 50, 100, 200) | `method`, `route` (template) | SQL statements executed while handling one HTTP request, including tasks the request spawned. |
| `rudix_db_pool_checked_out` | Gauge (read at scrape time) | none | Connections currently checked out of the API engine's pool. |
| `rudix_db_pool_size` | Gauge (read at scrape time) | none | Configured persistent pool size. |
| `rudix_db_pool_overflow` | Gauge (read at scrape time) | none | Current overflow (negative while below the pool size). |

Notes:

- Statement counting is on by default and can be turned off with
  `METRICS_DB_QUERY_COUNTING_ENABLED=false`. The listener only increments an in-memory
  counter; no SQL text or parameters are recorded.
- Statements outside an HTTP request (Celery tasks, startup, WebSocket sessions) are not
  counted.
- Pools without these statistics (`NullPool`, `StaticPool`) export no pool samples instead of
  failing the scrape.
- All values are per API process. With several workers or replicas, scrape and compare each.
- Suggested alerts once the baseline exists: `rudix_db_pool_checked_out` at or above
  `rudix_db_pool_size` plus the maximum overflow for several minutes (pool exhaustion), and
  p95 of `rudix_db_queries_per_request` for chat routes above the roadmap target.

### Pool wait, pool timeouts, and RLS soft denials (0.4.0)

| Metric | Type | Labels | Meaning |
|---|---|---|---|
| `rudix_db_pool_wait_seconds` | Histogram (0.5 ms to 30 s) | none | Time to check a connection out of the API engine's pool (`TimedAsyncAdaptedQueuePool`). |
| `rudix_db_pool_timeouts_total` | Counter | none | Checkouts that gave up after `DB_POOL_TIMEOUT` seconds (`sqlalchemy.exc.TimeoutError`). |
| `rudix_rls_soft_denials_total` | Counter | `table` | In `RLS_ENFORCEMENT=soft`, ORM statements and flushes on a strict RLS table with no tenant bound, which `strict` would deny. |
| `rudix_rls_resolved_tenant_bindings_total` | Counter | `path` (`agent_trace_share`, `auth_audit`, `bot_inbound`) | Tenants bound by unauthenticated paths from the token, user, or installation they resolved (0.5.0). |

- Alerts, group `rudix-db` in `infra/observability/prometheus/alerts.yml`:
  `RudixDbPoolTimeouts` (critical, any pool timeout in 5 minutes, for 5 minutes) and
  `RudixRlsSoftDenials` (warning, any soft denial per table within 1 hour, for 1 hour).
- Each soft denial also writes a structured `rls.soft_denial` log line (logger
  `events.rls`, fields `table` and `operation`), at most once per table per 60 s per
  process. No SQL text, parameters, or row data are logged.
- The per-transaction session-context statement (`/* rudix:session-context */`) is not
  counted in `rudix_db_queries_per_request`.
- Pool behaviour under load (wait p95 and timeouts at the load-test concurrency) is a
  manual step of the `R03-09` baseline; no measurement is recorded yet.

### Rate limiting and credential usage buffering (R04-07, R04-06)

| Metric | Labels | Meaning |
| --- | --- | --- |
| `rudix_rate_limit_decisions_total` | `scope`, `decision`, `failure_mode` | Existing: every limiter decision. |
| `rudix_rate_limit_org_limited_total` | `scope` | Requests rejected by the organisation aggregate limit (not the per-user limit). |
| `rudix_usage_touch_buffered_total` | `kind` | API-key / service-account usage touches buffered in Redis. |
| `rudix_usage_touch_flushed_total` | `kind` | Touches written to the database by `usage.touch.flush`. |
| `rudix_usage_touch_dropped_total` | `kind`, `reason` | Touches dropped because Redis was missing (`redis_unavailable`) or failed (`redis_error`). |

`kind` is `api_key`, `service_account_token`, or `service_account`.

- A sustained rise in `rudix_rate_limit_org_limited_total` means one organisation is near its
  aggregate limit (scope limit x `RATE_LIMIT_ORG_LIMIT_MULTIPLIER`); raise the multiplier or
  the scope limit rather than disabling the organisation limit.
- `buffered` and `flushed` should track each other over a few flush intervals. `flushed`
  counts unique credentials per flush, so it is lower than `buffered` when a key is used more
  than once per interval. If `flushed` stays at zero while `buffered` grows, beat or the
  worker is not running `usage.touch.flush`.
- Any non-zero `rudix_usage_touch_dropped_total` rate means `last_used_at` is stale for those
  credentials; it is a Redis availability signal, not a request failure.
- The flush task logs `usage_touch.flushed` (rows) and, on a database error,
  `usage_touch.flush_failed` (rows re-buffered, error type) before Celery retries it.

### Retention and partition maintenance (R04-09)

| Metric | Labels | Meaning |
| --- | --- | --- |
| `rudix_retention_rows_deleted_total` | `table` | Rows deleted by `maintenance.retention.purge` (daily, 03:15 UTC) and, with `table="agent_runs"`, runs deleted by `agents.traces.purge` (daily, 03:30 UTC). |
| `rudix_partition_missing` | `table` | 1 when a partitioned table has no partition for next month, else 0. Set by `maintenance.partitions.ensure` (daily, 03:45 UTC). |

- With the default settings (every `RETENTION_<TABLE>_DAYS` unset), the counter stays at
  zero. A sudden jump after a configuration change is expected once and then flattens to the
  daily expiry rate.
- No table is partitioned in `0.4.0`, so `rudix_partition_missing` has no samples until an
  operator converts one (`docs/06_DATABASE_SCHEMA.md`, "Retention and partitioning").
  Alert `RudixPartitionMissing` (group `rudix-retention`, warning) fires when the gauge is
  1 for an hour. Inserts dated next month fail once that month starts, so create the
  partition before then.
- Both tasks log on `events.maintenance`:
  - `maintenance.retention.table_purged`: table, rows deleted, batches, organisations,
    whether the run was truncated;
  - `maintenance.retention.organization_purged`: table, organisation ID, rows, window;
  - `maintenance.retention.disabled`;
  - `maintenance.partitions.created`, `maintenance.partitions.dropped`, and
    `maintenance.partitions.ensure_failed` (table, error type).
- `truncated=true` on several days in a row means the backlog is larger than
  `RETENTION_DELETE_BATCH_SIZE` x `RETENTION_MAX_BATCHES_PER_RUN` per day. Raise one of the
  two, or let the backlog drain over several runs.

### Event-loop lag

The API runs a small background task (`LOOP_LAG_MONITOR_ENABLED`, default on; tick
`LOOP_LAG_MONITOR_INTERVAL_MS`, default 50) that measures how late it wakes up. A blocking
call on the event loop shows up as lag. It needs no labels.

| Metric | Type | Meaning |
|---|---|---|
| `rudix_event_loop_lag_seconds` | gauge | Worst lag in the current rolling 30-second window (resets each window, so one spike does not pin it). |
| `rudix_event_loop_lag_seconds_hist` | histogram | Lag of every monitor tick. |

- Sustained lag above roughly 100 ms means something is blocking the loop (a sync client
  call, CPU-heavy parsing). Object storage, Celery dispatch, and Qdrant search on request
  paths run through `asyncio.to_thread`; look for new sync calls first.
- `tests/test_event_loop_lag.py` is the regression probe for upload, download, retrieval,
  and enqueue.

### Application cache (R04-05)

| Metric | Labels | Meaning |
| --- | --- | --- |
| `rudix_cache_hits_total` | `namespace` | Values served from Redis (including in-process single-flight followers). |
| `rudix_cache_misses_total` | `namespace` | Values loaded from the database and written to Redis. |
| `rudix_cache_errors_total` | `namespace`, `operation` | Reads that fell back to the database. `operation` is `version`, `get`, `set`, `decode` (Redis error or timeout), `unavailable` (no Redis client), or `disabled` (`CACHE_ENABLED=false`). |
| `rudix_cache_invalidations_total` | `scope`, `result` | Post-commit version bumps. `scope` is `org` or `user`; `result` is `ok`, `error`, `unavailable`, `skipped` (sync session, no event loop), or `unresolved` (custom-role permission whose organisation could not be found). |

`namespace` is `auth_principal`, `permission_set`, or `feature_flags`.

- Hit ratio is `hits / (hits + misses)` per namespace. A warm authenticated request issues no
  auth statements; a low `auth_principal` hit ratio usually means frequent session refreshes or
  user-level writes (each bumps the user's version).
- Alert on a sustained rate of `rudix_cache_errors_total{operation!~"unavailable|disabled"}`:
  Redis is slow or failing and every request is reading the database again.
- Alert on any `rudix_cache_invalidations_total{result="error"}`: until the TTL passes, a
  revoked session, removed member, or changed permission may still be served from cache.
- Failures log `cache.fallback` and `cache.invalidation.failed` with namespace or scope and
  the error type; no values, tokens, or ids beyond the scope id are logged.

### Chat pipeline stages (R05-01)

`POST /api/v1/chat` and the chat WebSocket always run the staged chat pipeline (since 0.5.0 the
legacy bodies are gone; `CHAT_PIPELINE_V2` was removed in 1.0.0) and record one observation per stage run and per database session:

| Metric | Labels | Meaning |
|---|---|---|
| `rudix_chat_stage_seconds` | `stage` | Duration of one stage: `authorize`, `guard`, `resolve_config`, `shortcut`, `rewrite`, `direct_answers`, `retrieve`, `rerank_pack`, `generate`, `verify`, `persist`. |
| `rudix_chat_db_session_seconds` | `phase` | How long one pipeline database session was held: `read` (stages 1, 2, 4), `short` (one lookup in stages 5 to 9), `write` (stage 10). No session is open while a model generates (R05-02). |

- `retrieve`, `rerank_pack`, and `generate` are skipped for blocked, scope-inventory, and
  guidance answers, so their counts are lower than the `authorize` count.
- A stage that fails still records its duration; the request then ends with the same safe
  error code as before (`retrieval_failed`, `generation_failed`, `chat_persistence_failed`).
- Stage timeouts and a run deadline exist but are off. When a later release turns them on, a
  timed-out stage logs `query.stage.degraded` with the stage name and reason only.
- The stage logs carry ids, counts, flags, and models; no question, prompt, answer, or document
  text.
- `CHAT_PIPELINE_V2` was removed in 1.0.0 (a set value logs `settings.removed_setting_present`);
  every chat request records the stage metrics.

### Chat streaming and time to first token (R05-03)

The WebSocket and `POST /chat/query/stream` (SSE) stream the answer as it is generated.

| Metric | Labels | Meaning |
|---|---|---|
| `rudix_chat_ttft_seconds` | `transport` (`ws`, `sse`) | Pipeline start to the first answer text sent: the first `generation.delta` in `live` mode, the first verified delta in `buffered` mode, or `generation.final` when no delta was sent (blocked or no-evidence answers). One observation per answer; `POST /chat` does not record it. |
| `rudix_chat_stream_cancelled_total` | `transport` | Answers cancelled before completion (`chat.cancel`, SSE client disconnect). |

- Dashboard: Grafana `06 - Rudix Chat Pipeline`
  (`infra/observability/grafana/dashboards/06-rudix-chat-pipeline.json`) shows TTFT p50/p95 per
  transport, cancellations, `rudix_chat_stage_seconds` p95, `rudix_chat_stage_skipped_total`,
  `rudix_llm_breaker_state`, and `rudix_chat_tokens_total`. The skipped-stage panel stays empty
  until the budget metrics ship (R05-04).
- Alert: `RudixChatTimeToFirstTokenHigh` (group `rudix-chat-streaming` in
  `infra/observability/prometheus/alerts.yml`) fires when TTFT p95 stays above 2.5 s for
  10 minutes. The 2.5 s target is not measured in CI (no load environment); it is checked in
  the staging load baseline.
- Buffered answers (strict grounded verification, blocking AI-policy rules, tree search,
  `CHAT_STREAM_MODE=buffered`) wait for verification, so their TTFT is close to the full
  answer latency. Compare TTFT with `rudix_chat_stage_seconds{stage="verify"}` before tuning.
- A cancelled answer writes one `usage_events` row with `event_type =
  "chat.completion.cancelled"`: the tokens already spent (provider-reported usage, else chars / 4
  estimates with `metadata.usage_estimated = true`), no chat message, and no question counted.
  Usage dashboards that sum `chat.completion` rows do not include these; add the event type
  when reporting total spend.
- Logs: `chat.stream.cancelled` (transport, stream mode, ids) and
  `chat.stream.cancelled_usage_failed` (error type only) when the partial-usage write fails or
  times out; `chat.sse.stream_started` when an SSE stream passed stages 1-3. No question,
  prompt, answer, or document text is logged.

### Chat token ledger and context injection scan (R05-07, R05-09)

Every provider call of a chat run is recorded in a per-request token ledger. **Reported totals
change:** the `chat.completion` usage event's `input_tokens`, `output_tokens`, and `cost_usd`
are now the ledger totals, so they include the auxiliary calls (query rewriting, every rerank
batch, conflict detection, the grounded verifier, the refiner, and every tree-search
candidate) next to the query embeddings and the answer. Before 0.5.0 they counted the
embedding and the answer only. Dashboards and cost reports built on usage events show higher
numbers for runs with auxiliary stages on; the assistant message's token columns still hold
the embedding and answer tokens.

- `usage_events.metadata.token_ledger` lists one entry per call:
  `{stage, provider, model, prompt_tokens, completion_tokens, cached_tokens, cost_usd,
  estimated}`. Stages: `rewrite`, `retrieve` (query embeddings, one per retrieval query, sub-queries included),
  `rerank` (one per batch), `conflict`, `generate` (answer, guidance, and each tree-search
  candidate), `verifier`, `refiner`. No text is stored.
- Auxiliary costs use the configured LLM token prices (`OPENAI_LLM_*_COST_PER_MILLION_TOKENS_USD`;
  rerank uses `RERANK_*_COST_PER_MILLION_TOKENS_USD`); embedding entries carry no cost.
- The organisation's `tokens` quota (`QuotaType.tokens`) is incremented by the run's total
  tokens in the same transaction as the question count.
- A provider call that completed but returned unparseable output is still recorded; a call that
  timed out or failed before a response is not.

| Metric | Labels | Meaning |
|---|---|---|
| `rudix_chat_tokens_total` | `stage`, `kind` (`prompt`, `completion`, `cached`, `cache_write`) | Tokens of every ledger entry, counted once the run is persisted. |
| `rudix_chat_context_injection_flagged_total` | `action` (`flag`, `downrank`, `drop`) | Retrieved chunks that matched a prompt-injection pattern after rerank. |

- `sum by (stage) (rate(rudix_chat_tokens_total[1h]))` shows which auxiliary stage drives cost.
- A rising `rudix_chat_context_injection_flagged_total` points at uploaded documents with
  instruction-like text; the log event `chat.context.injection_flagged` carries the action and
  counts, and the answer's trust metadata (`context_injection`) lists the chunk ids.

### Token use per question

Written once per persisted chat run, from the token ledger (`app/core/metrics_tokens.py`).
Labels are fixed codes; organizations, users, and models are never labels.

| Metric | Labels | Meaning |
|---|---|---|
| `rudix_chat_question_tokens` (histogram) | `profile` (`standard`, `balanced`, `economy`) | Prompt and completion tokens of one question, all stages. |
| `rudix_chat_question_model_calls` (histogram) | `profile` | Provider calls of one question. |
| `rudix_chat_model_calls_total` | `stage` | Provider calls by ledger stage. |
| `rudix_chat_single_flight_total` | `result` (`shared`, `not_reusable`, `timeout`) | Questions that waited for an identical running one. |

- Tokens by stage: `sum by (stage) (rate(rudix_chat_tokens_total{kind="prompt"}[1h]))`.
- Provider-cached share of the input: `sum(rate(rudix_chat_tokens_total{kind="cached"}[1h])) /
  sum(rate(rudix_chat_tokens_total{kind="prompt"}[1h]))`.
- `RudixChatTokensPerQuestionRise` (`infra/observability/prometheus/rules/tokens.yml`) fires
  when the 30-minute average is more than 1.5 times the average of the day before, for 15
  minutes, with more than 20 questions in the window. What to do: compare
  `rudix_chat_tokens_total` and `rudix_chat_model_calls_total` by stage with the day before;
  then check the last deployment, a changed token profile or RAG profile (more or larger
  chunks), a newly enabled helper stage, and a falling answer cache hit rate. A rise in
  `not_reusable` or `timeout` of the single flight costs latency, not tokens.
- `rerank.output_cap_too_small` in the logs: the LLM reranker was skipped
  (`RERANK_SKIP_IMPOSSIBLE_OUTPUT_ENABLED`, off by default, on in `balanced` and `economy`)
  because its answer cannot fit its output cap; the vector order was used. With the switch off
  the same line follows one `rerank.failed` per hour, process and organization: the provider cut
  that answer at the cap, and the calls after it are saved. Reranking gives nothing there until
  `RERANK_COMPACT_PROMPT_ENABLED` or a dedicated reranker is on (docs/03, "Token profiles").
- CI: `backend/tests/test_token_budget.py` runs the pipelines offline against recorded token
  counts and fails above the recorded value plus 2 percent, or with one more model call.
  `make token-accounting` prints the tables; after a deliberate change run
  `make token-accounting-update` and review the diff of `tests/fixtures/token_accounting`.
  The answers are canned: these are token counts, not a measure of answer quality.

### Provider resilience and chat resume (R05-06, R05-13)

Every chat provider call passes a circuit breaker per provider and model and, when
`LLM_ORG_MAX_CONCURRENT_CALLS > 0`, one slot of the organisation's Redis semaphore.
WebSocket runs are buffered in Redis so a dropped socket can resume.

| Metric | Labels | Meaning |
|---|---|---|
| `rudix_llm_breaker_state` | `provider`, `model` | Breaker state: `0` closed, `1` half-open, `2` open (per API replica). |
| `rudix_llm_breaker_transitions_total` | `provider`, `model`, `state`, `scope` | Transitions, by the state entered (`open`, `half_open`, `closed`). `scope` is `platform` (the platform key) or `organization` (an organization's own key, R11-07); filter on `scope="platform"` for platform-wide alerts. |
| `rudix_llm_org_concurrency_rejected_total` | none | Calls answered `provider_busy` because the organisation's limit stayed reached for `LLM_ORG_SEMAPHORE_WAIT_MS`. |
| `rudix_llm_org_semaphore_unavailable_total` | none | Calls admitted without a lease because Redis was missing or failing (fail open). |
| `rudix_llm_cached_prompt_tokens_total` | `provider`, `model` | Prompt tokens the provider reported as served from its prompt cache (OpenAI `prompt_tokens_details.cached_tokens`). |
| `rudix_chat_ws_resume_total` | `outcome` (`replayed`, `rebuilt`, `unavailable`, `redis_unavailable`) | `chat.resume` commands. |
| `rudix_chat_ws_drop_total` | `outcome` (`completed`, `cancelled`, `cancelled_no_grace`) | Runs whose socket dropped: finished in the grace window, cancelled when it ended, or cancelled at once (grace `0`, no Redis, or a failed buffer). |
| `rudix_chat_resume_buffer_errors_total` | none | Resume buffer writes that failed; the run continues unbuffered. |

- The breaker opens after `LLM_BREAKER_FAILURE_THRESHOLD` (5) transient failures (provider
  unreachable, 5xx, timeouts, stream gaps above `LLM_STREAM_IDLE_TIMEOUT_SECONDS`) within
  `LLM_BREAKER_WINDOW_SECONDS` (30), stays open `LLM_BREAKER_OPEN_SECONDS` (30), then lets
  `LLM_BREAKER_HALF_OPEN_PROBES` (1) calls test the provider. Validation errors, rate limits,
  and other 4xx answers never count. While it is open, the answer goes straight to the
  profile's fallback provider (no retry backoff; `fallback_reason = "BreakerOpenError"` in the
  trust metadata) or fails with `generation_failed`. Breaker state is per replica.
- Alerts (group `rudix-llm-resilience` in `infra/observability/prometheus/alerts.yml`):
  `RudixLlmBreakerOpen` when a breaker stays open for 5 minutes, and
  `RudixLlmOrgConcurrencyRejections` when organisations hit their concurrency limit.
- Prompt caching: no template is reordered for caching in 0.5.0; cached tokens are recorded as
  reported (ledger `cached_tokens`, `rudix_chat_tokens_total{kind="cached"}`, and the metric
  above). A provider that does not report them shows `0`. 1.2.0 (R12-04):
  `PROMPT_CACHE_LAYOUT_ENABLED` puts the static rules first so providers can cache them
  (docs/03, "Prompt layout for provider caching"), and the ledger also records prompt tokens
  written to the cache (`cache_write_tokens`, `rudix_chat_tokens_total{kind="cache_write"}`).
  Cost estimates price cached reads at the catalogue's cached rate; cache writes are priced as
  ordinary input tokens. Compare the cache hit rate of `token_baseline_report.py` with the
  layout on and off before turning it on by default.
- Lean answer prompt (1.2.0, R12-05): `CHAT_LEAN_PROMPT_ENABLED` shortens the answer prompt
  (one header line per context block, no IDs or scores, no snippet in the output schema) and
  `CHAT_ANSWER_MAX_OUTPUT_TOKENS` caps the answer's output tokens (docs/03, "Lean answer
  prompt and output"). Both are off by default. Before turning them on, compare the
  `generate` stage input tokens and the faithfulness, citation-accuracy, and refusal-accuracy
  metrics of `token_baseline_report.py` with each setting on and off; no figure is recorded
  until that run. With a low output cap, watch the `retry_count` of `chat.completion` usage
  events and the not-found rate: an answer cut off mid-JSON is retried with the full prompt.
- Answer repair (1.2.0, R12-06): `rudix_chat_answer_repairs_total{step,outcome}` counts how a
  malformed answer was handled (docs/03, "Malformed answers"). A high `regenerate` count
  means repairs are not enough: check the `utility` `failed`/`rejected` outcomes and consider
  `CHAT_ANSWER_STRUCTURED_OUTPUT_ENABLED`. `error` outcomes of the `utility` step point at the
  helper model's provider. Repair tokens appear as the `answer_repair` stage of the ledger.
- Adaptive pipeline depth (1.2.0, R12-07): skipped stages count in
  `rudix_chat_stage_skipped_total` with reasons `simple_question` (rewrite),
  `confident_answer` (verify), and `no_source_disagreement` (conflict), next to the budget
  reasons. Trust metadata `pipeline_depth` explains each answer. To catch a regression the
  skips hide, keep `CHAT_ADAPTIVE_VERIFIER_SAMPLE_RATE` above `0` and compare the verifier
  verdicts of sampled answers with those of low-confidence ones; R12-11 compares accuracy and
  calls per question with each switch on and off. No figure is recorded until that run.
- Agent tool cache (1.3.0, R13-06): `rudix_chat_result_cache_total{cache="agent_tool",result}`
  with `hit`, `miss`, `stored`, `skipped` (scope too large), and `error`.
- Retrieval quality (1.2.0, R12-10): `rudix_chat_retrieval_quality_total{feature,result}`
  counts `query_filters` (`applied`, `skipped` when the filter matched no or every document)
  and `near_duplicates` (`collapsed`, by chunk count). Logs `query.retrieval.filters_applied`
  and `query.retrieval.duplicates_collapsed` carry counts and filter kinds only. The
  not-found threshold is calibrated on the evaluation set (refusal accuracy) in R12-11; no
  figure is recorded before that run.
- Result caches (1.2.0, R12-08): `rudix_chat_result_cache_total{cache,result}` counts
  lookups and stores of the `rewrite`, `retrieval`, `answer`, and `semantic_answer` caches
  (`hit`, `miss`, `stored`, `not_cacheable`, `skipped` for a scope too large to fingerprint,
  `error` for a failed lookup or store, which is served as a miss, `stale_access` for a hit
  dropped because the user may no longer cite a cached chunk or citation);
  the per-namespace `rudix_cache_hits_total` and `rudix_cache_errors_total` also cover
  `query_rewrite`, `chat_retrieval`, `chat_answer`, and `chat_answer_semantic`. Usage events
  of cached answers carry `metadata.cache_hit` and zero model tokens, so the answer-cache hit
  rate is also the share of `chat.completion` events with `cache_hit`. Many `not_cacheable`
  answers mean most answers are low confidence or degraded; many `skipped` mean large scopes
  (raise `CHAT_ANSWER_CACHE_MAX_SCOPE_DOCUMENTS` only with the extra fingerprint read in
  mind). The fingerprint read runs on every grounded question, hit or miss; its time is in
  `latencies_ms.permission_fingerprint`, observed as
  `rudix_rag_stage_duration_seconds{stage="permission_fingerprint"}`. If it grows on
  organisations with many documents, lower `CHAT_ANSWER_CACHE_MAX_SCOPE_DOCUMENTS`. A steady
  share of `stale_access` means access changes often within the TTLs; it is safe (a miss) but
  lowers the hit rate. A rewrite cache that is off or unreachable counts nothing (no miss).
  Evaluation runs with `pipeline: "chat"` bypass every result cache by default
  (`cache_mode: "cold"`); a `warm` run measures hit rates (see "Evaluation through the chat
  pipeline" below). No hit rate is recorded until a measured run.
- Follow-up questions (1.2.0, R12-09): `rudix_chat_history_condense_total{method}` counts
  questions in a session with `CHAT_HISTORY_MODE=condense` by `no_history`, `unchanged`
  (deterministic pass, no call), `model`, `fallback`, and `not_grounded` (not condensed
  because the answer mode, a block, or a scope-inventory question skipped the stage); condense tokens are the `condense`
  stage of the ledger, and `chat.completion` usage events carry
  `metadata.conversation_history`. Many `fallback` runs point at the helper model (reasons
  `error`, `invalid_output`) or at injection-like history (`injection`); a budget fallback
  also appears in `rudix_chat_stage_skipped_total{stage="condense"}`.
  `rudix_chat_history_summary_total{outcome}` counts summary task runs (`updated`, `restricted`,
  `up_to_date`, `conflict`, `session_missing`, `failed`); summary tokens are
  `chat.history_summary` usage events (runs that end as `conflict` or `failed` after a
  completed call carry `metadata.outcome`). R12-11 compares accuracy on follow-up questions
  with the mode on and off before the default changes; no figure is recorded until that run.
  Answer-mode classification runs on the question as asked, so a short follow-up ("Why?")
  that is not classified `grounded` is never condensed (`method="not_grounded"`, also in
  `metadata.conversation_history`) and is
  answered without its history; R12-11 also measures that share before deciding whether to
  classify the standalone question or let the follow-up check override the mode.
- A rising `rudix_chat_ws_drop_total{outcome="cancelled"}` with few
  `rudix_chat_ws_resume_total{outcome="replayed"}` means clients do not resume within
  `CHAT_WS_RESUME_GRACE_SECONDS`. Many `unavailable` resumes point at expired buffers
  (`CHAT_RESUME_BUFFER_TTL_SECONDS`) or clients resuming the wrong message id.
- Organization keys (1.1.0, R11-07): with `FEATURE_ENABLE_ORG_MODEL_CREDENTIALS` on, calls on
  an organization's own key use a breaker per organization, provider, and model; those breakers
  count transitions under `scope="organization"` (no organization label) but do not set
  `rudix_llm_breaker_state`, so one organization's failing key never fires a platform alert. `rudix_provider_client_cache_size`
  (gauge, no labels) is the number of organization-key clients held by the process (bounded by
  `PROVIDER_CLIENT_CACHE_MAX_SIZE`). Logs: `provider.credential.not_configured` (organization,
  provider, reason `no_credential`/`credential_invalid`/`credential_unavailable`),
  `provider.credential.marked_invalid`, `provider.credential.decrypt_failed` (error type only),
  `provider.credential.touch_failed`, and `provider.factory.unscoped_call` (a model call with no
  organization; once per provider and process). No key, key fragment, or provider message is
  logged.
- Organization embedding generations (1.1.0, R11-08): logs `vector_index.org.change_requested`
  and `.change_unchanged` (organization, provider, model, generation),
  `vector_index.org.build_progress` (documents done and total of the organization),
  `vector_index.org.generation_activated` (`replaced_platform`), `vector_index.org.purged`
  (collection count), and `vector_index.org.refresh_failed` (error type). Re-embed tokens are
  `document.embedding` usage events with `metadata.reason=org_embedding_reindex` and
  `embedding_provider`. A switch that stays `building` means `vector_index.org_build` is not
  running on the reindex queue, or a document keeps failing its point count (transient
  retries); check the task's failed-job rows.
- Organization key API (1.1.0, R11-09): logs `model_credential.stored` (organization,
  provider, outcome, version), `model_credential.revoked`, `model_credential.verification_failed`
  (provider, reason code, error type), `auth.reauth.consumed` / `.rejected`,
  `rate_limit.org_action.exceeded`, `provider.credential.base_url_not_allowed`, and
  `egress_guard.blocked{target="model_provider"}`; audit actions `model_credential.*` and
  `auth.reauth.succeeded` / `.failed`. Repeated `verification_failed` with `network` points at
  the provider or the egress path; `invalid_key` means the owner must set a new key. No key,
  key fragment, or provider message is logged.
- Model-call tracing and cost (1.1.0, R11-10): every chat and embedding call goes through
  `trace_llm_call` once (chat in `ResilientChatProvider`, including every streaming path; a
  stream closed before it finished is traced with error code `cancelled`; embeddings in the
  OpenAI, local, and Gemini adapters). A call refused by an open breaker makes no model call
  and is not traced. Each trace carries the organization, hashed user, provider, model, task
  type (the chat answer's profile task, `query_rewrite`, `rerank`, `answer_verification`,
  `conflict_detection`, `answer_refinement`, `query_embedding`, `document_embedding`,
  `graph_extraction`, `evaluation_judge`, `diagnostics`, `agent_tool`, else the operation
  `chat` or `embedding`), `credential_source` (`organization` or `platform`), input, output,
  and cached input tokens, cost, latency, outcome, and an error code (the exception class,
  never its message). Traces hold metadata only, never a prompt, completion, or document
  text. New counter `rudix_llm_calls_total{provider,task_type,credential_source,outcome}`
  (`outcome` is `success` or `error`; no organization label); the 0.5.0
  `rudix_llm_requests_total` keeps its labels. `LANGFUSE_TRACE_MODEL_CALLS=false`
  stops the per-call platform Langfuse generations (the counter and usage rows stay).
  Since 1.4.0 (R14-04) a trace also carries `document_id` in its metadata when the calls
  are made for one document (graph extraction); graph extraction calls on the utility
  profile are traced with task type `utility`, the same as their usage event.
- Graph extraction cost per document (1.4.0, R14-04): each extraction run writes one usage
  event `document.graph_extraction` (input, output and cached tokens, catalogue cost,
  provider, model, `credential_source`, `task_type` `graph_extraction` or `utility`,
  `metadata.document_id`, `metadata.llm_calls`); none when no call completed. Sum it per
  `metadata.document_id` with `document.embedding` for a document's indexing cost. A stage
  that runs the extraction again makes, and records, new calls. A failed
  `extract_entities` / `extract_relations` stage logs, records, and reports only the
  exception class (`error_type`), never its message (it can carry driver or provider text).
- Cost (R11-10): `MODEL_PRICE_CATALOG` (JSON, USD per million tokens,
  `{"anthropic": {"*": {"input": 3, "output": 15, "cached_input": 0.3}}}`) prices each call by
  provider and model (`*` for any model of the provider); for the answer task a profile's
  `cost_metadata` (`input_cost_per_million_tokens_usd`, `output_...`, `cached_input_...`)
  wins (auxiliary stages such as rerank, rewrite, verification, refinement, and conflict
  detection are priced from the catalogue, as before 1.1.0), and a provider
  or model missing from the catalogue falls back to the `OPENAI_*_COST_PER_MILLION_TOKENS_USD`
  rates, so an empty catalogue keeps the pre-1.1.0 costs. Cached input tokens are billed at
  `cached_input`, else at `input`. Usage rows record `credential_source` (`mixed` when one row
  covers calls on both kinds of key; NULL before 1.1.0 or without a model call) and
  `cached_input_tokens`. The source is collected for chat answers, agent runs and tool calls,
  vector reindex rows, and ingestion `document.embedding` rows (each embed batch part keeps
  its sources, so a finalize in a later task still records them; parts written before 1.1.0
  and fully reused batches give NULL). Rows without a model, such as approvals, stay NULL.
  The usage dashboard and provider observability break usage down by
  provider and credential source.
- Organization Langfuse projects (R11-10): with `LANGFUSE_ORG_PROJECTS_ENABLED=true`, an owner
  can send the organization's traces to its own Langfuse project as well
  (`/model-credentials/observability`). Clients are pooled per organization
  (`LANGFUSE_ORG_CLIENT_POOL_SIZE`, least recently used dropped first). A client that is
  evicted, replaced by a settings change, or dropped is shut down in a short background
  thread (queue flushed, consumer threads stopped), so pool churn does not leak threads; the
  settings
  are reloaded after `LANGFUSE_ORG_SETTINGS_CACHE_SECONDS`; a change takes effect at once in
  the process that made it and within that time elsewhere. Logs: `model_observability.stored`
  and `.removed` (organization, version), `langfuse_org.load_failed`,
  `langfuse_org.decrypt_failed`, `langfuse_org.host_not_allowed` (a stored host that left
  `LANGFUSE_ORG_ALLOWED_HOSTS`; no traces are sent to it), `langfuse_org.client_failed` (error
  type only). No key is logged.
- Logs: `llm.breaker.transition` (provider, model, states), `llm.org_semaphore.rejected`,
  `llm.org_semaphore.unavailable`, `chat.ws.resume` (outcome, replayed count),
  `chat.ws.dropped_run` (outcome), and `chat.resume.buffer_failed` (error type). No question,
  prompt, answer, or document text is logged.
- Staging checks (not covered in CI): the `requires_redis` lane runs the semaphore and resume
  Lua scripts against Redis 7 (`TEST_REDIS_URL=... make test-postgres`), and a resume across
  two API replicas.

### Chat caches, verified-answer shortcut, and stage budgets (R05-04, R05-05)

| Metric | Labels | Meaning |
|---|---|---|
| `rudix_chat_query_embedding_cache_total` | `result` (`hit`, `miss`) | Query-embedding lookups; a miss calls the embedding provider (also when Redis is down or `CACHE_ENABLED=false`). |
| `rudix_chat_verified_answer_shortcut_total` | `result` (`hit`, `no_match`, `citation_rejected`, `over_cap`) | Stage 4 evaluations when `CHAT_VERIFIED_ANSWER_SHORTCUT_ENABLED=true` (shadow mode: a hit is not returned yet). |
| `rudix_chat_stage_skipped_total` | `stage`, `reason` (`deadline`, `budget`, `error`) | Optional stages cut short by `CHAT_TOTAL_DEADLINE_MS` or a `CHAT_STAGE_BUDGET_*_MS`; `verify` and `conflict` with `error` also when the helper call gave no usable result. In strict mode each such `verify` is a withheld answer: check the provider and its output limit. |
| `rudix_cache_hits_total`, `rudix_cache_misses_total`, `rudix_cache_errors_total` | `namespace` | Existing R04-05 cache metrics, now also for `ai_policy`, `rag_profile`, `answer_prompt`, `model_profile`, `chat_tool_policy`, `quota_policy`, `verified_answer_candidates`, `query_embedding`. |

- Embedding hit rate: `sum(rate(rudix_chat_query_embedding_cache_total{result="hit"}[1h])) /
  sum(rate(rudix_chat_query_embedding_cache_total[1h]))`. A hit records a zero-token
  `retrieve` entry in the token ledger, so embedding cost falls with the hit rate.
- Configuration cache health: `rudix_cache_misses_total` by namespace should stay near the
  write rate of the underlying rows; a sustained rise in `rudix_cache_errors_total` means the
  chat path is reading PostgreSQL again (correct, but slower).
- Shadow-mode shortcut: `rudix_chat_verified_answer_shortcut_total{result="hit"}` is the share
  of questions a verified card could answer; `citation_rejected` means cards whose citations
  the asker could not read or cite, or that point at deleted or out-of-scope documents.
  `over_cap` means the organisation has more published cards than the cap and the shortcut is
  skipped. The log event `query.verified_answer_shortcut.evaluated` carries the result and the
  card id only.
- Budgets: any `rudix_chat_stage_skipped_total` increase means answers were produced with a
  degraded step; the answer's trust metadata lists the step in `stage_degradations` and the
  log event `query.stage.degraded` carries the stage, reason, and action (no text). Budgets
  are off by default (`0`); turn them on per environment and watch this counter before
  tightening them.
- Statement budget: a warm-cache grounded HTTP question sends 30 SQL statements (cold: 50),
  asserted in `tests/test_chat_query_count.py`. The `0.5.0` exit criterion of 12 is not met;
  the remaining statements are document authorisation reads and the final write.
- The p95 latency target is not measured by these tests.

### Ingestion stages (R06-01)

Document processing runs as stages (`extract`, `clean_detect`, `dlp`, `chunk`,
`graph_extract`, `graph_relations`, `embed`, `index`, `finalize`), each recorded in
`document_processing_stages` for the run (`run_id` = the claiming Celery task id).

| Metric | Labels | Meaning |
|---|---|---|
| `rudix_ingest_stage_seconds` | `stage`, `outcome` | Duration of one stage run. `outcome` is `completed`, `failed`, or `skipped` (the stage was already completed for this run, so a retry or redelivery did not repeat it). |

- A rising `skipped` count after worker restarts is expected: redelivered tasks resume at the
  first unfinished stage instead of re-reading the file, re-running OCR, or re-embedding.
- Log events `ingestion.stage.completed`, `ingestion.stage.failed` (with `error_code`), and
  `ingestion.stage.skipped` carry the stage, document, organization, run id, attempt, and
  duration only; no document text. The existing `document.pipeline.stage` events and the
  pipeline explorer stage names (`extract`, `detect_ocr`, `ocr`, `detect_language`, `dlp`,
  `index_cleanup`, `chunk`, `extract_entities`, `embed`, `index`) are unchanged.
- `STAGE_LEASE_HELD` (transient) means another task holds a fresh lease on the same stage of
  the same run; `CLAIM_SUPERSEDED` (permanent) means another task took the processing claim
  before `finalize`, which then does not write `indexed`.
- The metric is recorded only when `METRICS_ENABLED=true`. Per-stage latency is not measured
  by the tests; no latency target is set here.

### Ingestion chain, outbox, and worker tenant binding (R06-01 part 2)

With `INGEST_PIPELINE_MODE=chain` each stage is its own Celery task; graph extraction runs
after `finalize` on its own queue.

| Metric | Labels | Meaning |
|---|---|---|
| `rudix_ingest_stage_tasks_total` | `stage`, `outcome` | Stage task deliveries: `completed`, `skipped` (row already completed; the next stage is dispatched again), `superseded` (the claim moved), `lease_held` (another delivery holds a fresh lease), `rerun_producer` (a needed artifact was missing). |
| `rudix_outbox_messages_total` | `task`, `outcome` | Request-path dispatches: `published` (after commit), `deferred` (publish failed, row pending), `relayed` (published by `outbox.relay`), `failed` (gave up after `OUTBOX_MAX_ATTEMPTS`), `duplicate` (dedupe key existed). |
| `rudix_worker_tenant_mismatch_total` | `task` | Tasks stopped because the entity belongs to another organisation than the message named. Any non-zero value is investigated. |

- Logs: `ingestion.stage_task.<outcome>`, `ingestion.stage.dispatched`,
  `ingestion.stage.dispatch_failed`, `ingestion.graph_extract.failed` (with `error_code`),
  `graph.relation_sync.completed`, `graph.relation_sync.failed`,
  `graph.relation_events.queued` (counts and the exception class only, 1.4.0),
  `graph.document.graph_deleted`, `graph.document.graph_delete_failed`,
  `graph.relation_events.delete_resync_failed`, `ingestion.graph_extraction.usage_failed`
  (R14-04),
  `outbox.publish_deferred`, `outbox.relay_completed`, `outbox.relay_gave_up`,
  `task.tenant_mismatch`, and `document.stage_artifacts.purged`. They carry ids, stage, run id,
  counts, and exception class names; never document text, task arguments, or broker URLs.
- A pipeline-explorer run spans all stage tasks of one run (its id is kept in the extract
  stage row's metrics); graph events are appended after `finalize`.
- Alert ideas: `deferred` outbox count rising while `relayed` stays flat (broker down);
  `superseded` or `lease_held` rising (duplicate publications or competing claims).
- No throughput or latency figure is recorded for the chain; the tests assert call counts.

### Ingestion throughput

| Metric | Labels | Meaning |
|---|---|---|
| `rudix_ingest_pages_total` | `kind` (`ocr`, `pdf`), `path` (`parallel`, `in_process`) | Pages handled by the Python engines. OCR that stays `in_process` for documents of several pages means a CPU budget of 1 or page workers that cannot start. |
| `rudix_ingest_page_worker_lost_total` | `kind`, `reason` (`crashed`, `timed_out`, `unavailable`, `open_failed`) | Page worker processes that ended before answering, could not start, or could not open the user's file (`open_failed`, not alerted). |
| `rudix_ingest_pages_lost_total` | `kind`, `reason` (`crashed`, `timed_out`) | Pages that ended two processes (the stage fails and is retried) or passed a configured page time limit (stored without text). Any increase alerts. |
| `rudix_ingest_stage_handoffs_total` | `stage` (the next one), `path` (`continued`, `published`) | Whether the next stage ran in the same message (fast lane) or was queued. |
| `rudix_embedding_rate_limited_total` | none | Document embedding requests the provider refused with a rate limit and that were retried. |

- Alerts (`infra/observability/prometheus/rules/ingestion.yml`): `RudixPageWorkersUnavailable`,
  `RudixPageWorkersLost`, `RudixPagesLost`, `RudixEmbeddingRateLimited` (all warnings). Actions: `docs/27`,
  "Ingestion throughput".
- With the fast lane one task covers several stages: compare stages with
  `rudix_ingest_stage_seconds`, not with the task duration, and expect fewer messages in
  `rudix_celery_queue_wait_seconds`.
- Logs: `ingestion.page_worker_lost` (kind, reason, page count, first page number),
  `ingestion.page_lost` (kind, reason, page number), `ingestion.page_workers_unavailable` and
  `ingestion.page_workers_open_failed` (kind, exception class), all with document, organization,
  and run ID; `ingestion.page_slots_unavailable`, `ingestion.stale_copies_removed` (counts).
  Page workers log nothing themselves and their standard error is discarded.

### Text accuracy of ingestion

`backend/scripts/ingest_accuracy_benchmark.py` counts facts of generated PDF, DOCX, and TXT
files that are right in the finished chunks. `--set unseen` holds layouts no rule was tuned on:
when one of them leads to a repair, move it to the tuned set and write a new one. Before and
after: 91 and 126 of 133 unseen facts
([figures and limits](./roadmap/INGESTION_THROUGHPUT_PLAN.md)). `tests/test_ingest_accuracy.py`
runs the tuned set. `--speed` times full text pages.

### OCR accuracy

`backend/scripts/ocr_accuracy_benchmark.py` measures character and word error rate (CER, WER),
table cell F1 (a value counts only in its row and column), and the share of chart labels found,
on 71 generated documents in three sets. `main` was used for tuning. `held-out` was written
after that; five of its cases failed on the first run and led to repairs. `final-check` was
written after those repairs; its first run gave WER 0.032, F1 0.80, and label recall 0.82, and
led to a repair for noisy low-resolution scans.

Means, develop before this change against the new default:

| Set | Text WER | Table cell F1 | Chart label recall |
|---|---|---|---|
| main (33) | 0.47 -> 0.00 | 0.18 -> 1.00 | 0.62 -> 1.00 |
| held-out (20) | 0.54 -> 0.03 | 0.14 -> 1.00 | 0.84 -> 1.00 |
| final-check (18) | 0.46 -> 0.00 | 0.00 -> 0.99 | 0.61 -> 0.94 |

WER per condition, before and after: 3 degrees skew 0.05, 0.00; turned by 90 degrees 1.00, 0.00;
noise 0.37, 0.00; two columns 0.77, 0.00; German, language not set 0.23, 0.00; Arabic and Persian,
language not set 1.00, 0.00; broken text layer 1.00, 0.00; blurred at 100 dpi 0.25, 0.17 (the weakest
case left).

CPU time per recognized page on a laptop (median): 0.26 s before, 0.5 to 0.6 s for a clean page
now, 1 to 2.5 s (4.4 s at worst) for turned, foreign-language, or noisy pages that are read more
than once. Pages with a text layer stay at about 0.01 s. Peak memory of the page process: 171 MB
for a clean page (243 MB before), 293 MB for a noisy 300 dpi page, plus up to 100 MB for Tesseract.

The pages are generated, so they are cleaner and more regular than paper from a real scanner,
and there are few of them. The numbers show that a condition works, not the error rate on
customer documents. Handwriting, stamps over text, photographed pages, and tables with many
nested headers are not measured.

### Vector writes, embedding reuse, and Qdrant clients (R06-02, R06-06, R06-07)

| Metric | Labels | Meaning |
|---|---|---|
| `rudix_embedding_cache_hits_total` | `outcome` | Embed-stage chunks whose vector was reused from the vector index (`hit`) or sent to the provider (`miss`). A reindex of unchanged documents is all `hit`; a hit ratio that drops to zero after a deploy means the lookup fails (log `ingestion.embedding_reuse_lookup_failed`) or the `chunk_hash` payload index is missing. |

- The `document.embedding` usage event counts only embedded chunks, so reindex cost falls
  with the hit ratio; tokens of reused chunks are not counted.
- The pipeline-explorer stage `index_cleanup` now runs after `index` (stale points of other
  runs are deleted after the upserts) and reports `point_count`. Error codes:
  `QDRANT_POINT_COUNT_MISMATCH` (transient: the document's point count differs from its
  embeddable chunks after cleanup), `QDRANT_CLEANUP_FAILED`, `QDRANT_CLEANUP_FILTER_INVALID`.
- Logs: `qdrant.async_client.created` (kind, timeout), `qdrant.collection.missing_on_write`
  (the write path bootstrapped a missing collection), `qdrant.collection.tuning_differs`
  (configured tuning differs from an existing collection; nothing is changed),
  `qdrant.bootstrap.completed` / `qdrant.bootstrap.failed`, `worker.qdrant_bootstrap_failed`.
- Recall: every tuning setting defaults to the server default and `QDRANT_STORE_PARENT_TEXT`
  stays `true`, so retrieval results on the evaluation set cannot change from these items
  unless an operator sets a value. Run the accuracy gate on a staging collection before
  setting any of them (`docs/27`, "Vector writes and memory").
- Memory: `tests/test_ingestion_memory_bounds.py` bounds the traced Python memory of the
  extract path (a 64 MiB TXT under 16 MiB, a 300-page PDF of about 2.8 million characters
  under 4 MiB); these are test bounds, not production measurements. No latency figure is
  recorded for the async clients or for parent-text resolution.

### Connector sync pages, rate limits, and caps (R06-11)

| Metric | Labels | Meaning |
|---|---|---|
| `rudix_connector_sync_pages_total` | `provider`, `mode` | Pages committed by connector sync runs (`full`, `incremental`). |
| `rudix_connector_sync_rate_limited_total` | `provider`, `outcome` | Provider rate limits: `inline` (slept up to `CONNECTOR_SYNC_MAX_INLINE_BACKOFF_SECONDS`, same page retried) or `requeued` (checkpoint kept, run re-enqueued with the Retry-After countdown). |
| `rudix_connector_sync_deferred_total` | `reason` | Runs held back or re-enqueued: `org_cap`, `connection_cap`, `lease_held`, `lease_lost`, `rate_limit`, `error` (a temporary error, tried again later), `budget` (the task's time is used up, a new one continues), `time_limit`, `stale` (re-enqueued by `connectors.sync.reap`). |
| `rudix_connector_sync_stopped_total` | `code` | Runs that failed, by error code. |
| `rudix_connector_sync_stalled_runs` | `state` | Gauge set by `connectors.sync.reap`: unfinished runs without a committed step for longer than `CONNECTOR_SYNC_STALL_SECONDS` (`running`, `queued`, `waiting`). |

- Sync run rows report progress: `pages_committed`, `checkpoint_at`, `heartbeat_at`, and the
  counters move with every page commit.
- Logs: `connector.sync.page_committed`, `connector.sync.rate_limited`,
  `connector.sync.retry_scheduled`, `connector.sync.cancelled`, `connector.sync.resumed`,
  `connector.sync.lease_lost`, `connector.sync.cap_deferred`, `connector.sync.requeued`,
  `connector.sync.stale_runs_requeued`, and `connector.sync.item.tenant_mismatch`. They carry
  run, organisation, and provider ids and counters, never item content or credentials.
- Alerts (`rules/connectors.yml`): `RudixConnectorSyncStalled` (30 minutes),
  `RudixConnectorSyncWaitingLong` (6 hours), `RudixConnectorSyncLoopStopped`.
- Alert ideas: `requeued` rate limits rising for one provider (quota too small or caps too
  high); `stale` deferrals rising (workers dying or the stale threshold below the page time);
  `lease_lost` above zero (stale threshold too low).
- Measured in tests (SQLite, fake provider, pages of 1,000): a cancel issued during the fetch
  of page k+1 stops the run within 50 items of that page with k pages committed. No
  production throughput figure is recorded; real provider rate limits are a staging check.

### Chunk tenant backfill, multilingual keyword search, batched graph writes (R06-09, R06-10)

| Metric | Labels | Meaning |
|---|---|---|
| `rudix_chunk_backfill_rows_total` | none | `document_chunks` rows given `organization_id`, `fts_config` and `fts_vector` by `documents.chunks.backfill_tenant` or the backfill script. It stops growing when the backfill is done. |
| `rudix_graph_write_batches_total` | `kind` (`entity`, `alias`, `evidence`, `relation`), `outcome` (`written`, `failed`) | Neo4j UNWIND write transactions. Per document, about `ceil(rows / GRAPH_WRITE_BATCH_SIZE)` per kind, not one per item. |

- Logs: `documents.chunks.backfill_tenant.progress` (batches, rows updated, finished),
  `documents.chunks.backfill_tenant.batch_failed` (driver error class only),
  `keyword_search.tenant_column_checked` (once per process in `auto` mode),
  `graph.batch_write.failed` (kind, organisation, batch index and size, error class). None
  of them carry document text or Cypher parameters.
- Recall: `tests/test_keyword_multilingual_pg.py` shows that German, Spanish and French
  fixture questions find their chunks with `KEYWORD_SEARCH_MULTILINGUAL=true` and not with
  English stemming. This is a test on a small fixture set, not a measured recall figure.
  The live accuracy gate on staging decides the flag flips (runbook 27, "Keyword search
  settings").
- Bounded ranking: keyword search ranks at most `KEYWORD_SEARCH_CANDIDATE_LIMIT` matches.
  Keyword p95 staying flat as `document_chunks` grows is a staging load check (R03-09). No
  latency figure is recorded here.
- Alert ideas: `rudix_graph_write_batches_total{outcome="failed"}` above zero (Neo4j
  unavailable or rejected writes); `rudix_chunk_backfill_rows_total` flat while the dry run
  still reports remaining rows (task not running or blocked by lock timeouts).

### Worker pools, queues, time limits, and dead letters (R06-03, R06-04, R06-05)

| Metric | Labels | Meaning |
|---|---|---|
| `rudix_celery_queue_wait_seconds` | `queue` | Histogram: seconds from publication (header `rudix_published_at`, publisher clock) or the ETA, whichever is later, to a worker receiving the task. Recorded on `task_received` in the worker main process. |
| `rudix_celery_queue_depth` | `queue` | Ready messages per task queue (and `rudix.dead_letter` in quorum mode) from a passive `queue_declare` by `worker-default` every `WORKER_QUEUE_SAMPLE_INTERVAL_SECONDS` (30). |
| `rudix_celery_queue_consumers` | `queue` | Consumers per queue from the same sample. |
| `rudix_dead_letter_messages_total` | `outcome` | Dead-letter consumer: `recorded`, `duplicate` (task id already recorded), `no_tenant`, `malformed`, `error` (database error; requeued). |
| `rudix_celery_task_time_limit_total` | `task`, `kind` | Tasks stopped by a time limit (`soft`, `hard`). |

- `queue` is a configured queue name or `other`; the delay prefix that Celery's native
  delayed delivery adds to routing keys is stripped. No task arguments or ids are labels.
- Worker metrics are served by the worker main process on `WORKER_METRICS_PORT` (9808) when
  `WORKER_METRICS_ENABLED=true`; Prometheus scrapes `worker:9808` and each `worker-<pool>:9808`.
  The queue metrics above and hard time limits are recorded in that process. Before 0.8.0,
  metrics recorded inside a prefork child (task counters and durations from `task_prerun` /
  `task_postrun`, soft time limits) were not visible to it. Since 0.8.0 (R08-09) pools
  started by `python -m app.workers.pools` collect in multiprocess mode and export them (see
  "SLO rules and burn-rate alerts (0.8.0)"); a plain `celery ... worker` command still does
  not. `FailedJob` rows (`error_code` `task_soft_time_limit`) remain the record of soft limits.
- Alerts (group `rudix-workers` in `infra/observability/prometheus/alerts.yml`):
  `RudixDeadLetterQueueNotEmpty` (dead-letter depth above 0 for 10 minutes),
  `RudixCeleryQueueWaitHigh` (p95 wait above 300 s for 15 minutes),
  `RudixCeleryQueueDepthGrowing` (more than 100 ready and rising for 15 minutes),
  `RudixCeleryQueueWithoutConsumers`. Dashboard `07 - Rudix Worker Pools & Queues`.
- Logs: `worker.time_limit_exceeds_consumer_timeout` (start-up check),
  `dead_letter.recorded`, `dead_letter.duplicate`, `dead_letter.no_tenant`,
  `dead_letter.malformed`, `dead_letter.persist_failed`, `workers.queue_depth_unavailable`.
  They carry task name, task id, organisation, document id, queue, reason, and death count;
  never task arguments beyond those ids.
- The thresholds are starting points, not measured values; no queue wait or depth baseline has
  been recorded (the load test is a manual step in plan section 8).

### Vector index generations and reindex (R06-08)

- Metric `rudix_reindex_progress{generation}`: fraction of indexed documents (all
  organisations) a building generation holds, set by the build after each page. Metrics
  only; the admin API reports the caller's organisation.
- Logs: `vector_index.adopted`, `vector_index.generation.registered` (with `reason`, for
  example `startup_config_change`), `vector_index.embedding_model_differs` (startup warning),
  `vector_index.build.started` / `.progress` / `.completed`,
  `vector_index.generation.verified` (expected and actual points, `error_code`),
  `vector_index.alias.swapped`, `vector_index.alias.rolled_back`,
  `vector_index.generation.dropped`, `vector_index.dual_write_failed`,
  `vector_index.dual_write_incomplete`, `qdrant.collection.mismatch_deferred`,
  `vector_index.query.dimension_fallback`, `vector_index.generation_documents.forgotten`,
  `qdrant.collection.missing_on_delete`. They carry
  generation, model, counts, document and organisation ids; never document text.
- Usage events `document.embedding` with `metadata.reason` `vector_reindex` (build) or
  `vector_reindex_dual_write` (ingestion during a build) attribute the reindex cost per
  organisation.
- Watch after a swap: chat retrieval errors and latency for at least
  `VECTOR_INDEX_REGISTRY_CACHE_SECONDS`, and the accuracy gate; roll back if either regresses.
- No staging measurement has been recorded yet (plan section 8 item 4).

### Agent run steps, tokens, and tool calls (1.3.0, R13-07)

| Metric | Labels | Meaning |
|---|---|---|
| `rudix_agent_steps_total` | `kind` | Ledger entries as they are written: `model` (a `tool_loop` model call), `tool` (a tool step, any outcome), `final` (the grounded final answer). |
| `rudix_agent_tool_calls_total` | `tool_name`, `surface`, `effect`, `status` | Executor calls (`surface` `api` or `mcp`) and chat capabilities (`surface` `chat`); `status` is `success`, the safe error code (`approval_required`, `authorization_failed`, `validation_failed`, `timeout`, ...), or for chat `succeeded`, `failed`, `denied`. |
| `rudix_agent_run_tokens` | `status` | Histogram of the tokens of a run that ended (`completed`, `failed`, `cancelled`). |
| `rudix_agent_budget_exhausted_total` | `kind` | Runs ended by a budget: `steps`, `tool_calls`, `runtime`, `tokens`, `cost`, `repeated_calls`, `unknown`. Counts failed runs and completed runs with `outcome.budget_reached`. |
| `rudix_agent_runs_total` | `status` | Runs by terminal status. |

No organization, user, or run label (cardinality); use the usage events and the audit log
for per-tenant questions. The `agent.runtime` usage event is the sum over every step of the
run (`metadata.usage_steps`, `cached_input_tokens`), and the Langfuse trace `agent.run` has
one generation per model call and one span per tool step (metadata only). Watch:
`rudix_agent_budget_exhausted_total` by kind after changing the run caps, and the 95th
percentile of `rudix_agent_run_tokens` against `AGENT_RUN_MAX_TOTAL_TOKENS`.

### Agent runs in workers and the run stream (R06-13)

| Metric | Labels | Meaning |
|---|---|---|
| `rudix_agent_run_tasks_total` | `task`, `outcome` | `agents.run.execute` / `agents.run.resume` deliveries by the status they left the run in (`completed`, `failed`, `cancelled`, `waiting_approval`) or why they did nothing (`lease_held`, `not_runnable`, `not_found`, `lease_lost`). |
| `rudix_agent_runs_reaped_total` | `outcome` | `agents.runs.reap`: `requeued` (expired lease, `resume_count + 1`) or `failed` (`worker_lost` after `AGENT_RUN_MAX_RESUMES`). |
| `rudix_agent_tool_calls_reused_total` | `tool` | Side-effect tool calls answered from their completed row (same idempotency key) instead of executed again after a resume. |
| `rudix_agent_stream_events_total` | `source`, `outcome` | Stream events: `redis`/`published` and `redis`/`publish_failed` on the runtime side, `redis`/`streamed` and `database`/`streamed` on the endpoint side. |
| `rudix_worker_tenant_mismatch_total` | `task` | Also counts agent tasks whose run belongs to another organisation. |

- Logs: `agent.run.queued`, `agent.worker.task_finished` (task, run id, organisation,
  outcome), `agent.worker.run_failed` (exception class only), `agent.reaper.requeued`,
  `agent.reaper.worker_lost`, `agent.tool_call.reused`, `agent.stream.publish_failed`,
  `agent.stream.redis_fallback`, `agent.run.stream_opened`. The runtime's existing
  `agent.runtime.*` and `agent.step.*` events are unchanged. No log carries the objective,
  question, tool arguments, or outputs.
- Watch: a rising `rudix_agent_runs_reaped_total{outcome="requeued"}` means workers die
  mid-run (time limits, OOM, deploys without a grace period); any `failed` means a run
  exhausted its resumes. A high `lease_held` rate means duplicate deliveries.
  `publish_failed` means streams fall back to database polling.
- These metrics are recorded inside the task, so before 0.8.0 the prefork-child limitation
  of the section above applied to them; pools in multiprocess mode (R08-09) export them. The
  run rows (`status`, `resume_count`, `error_details.code`) stay the source of truth.
- No measured baseline exists yet; a live worker restart and Redis pub/sub are staging
  checks (plan section 8).

### Evaluation isolation (R06-12)

| Metric | Labels | Meaning |
|---|---|---|
| `rudix_evaluation_questions_in_flight` | none | Questions inside the per-target bound `EVALUATION_MAX_CONCURRENT_QUESTIONS` right now (answer, citation and LLM judge calls included). |
| `rudix_eval_index_cleanup_failures_total` | `store` | Unchanged; with `QDRANT_EVALUATION_COLLECTION` set, `qdrant` failures refer to that collection. |

- `evaluations.run` routes to `CELERY_QUEUE_EVALUATIONS`, which only the `eval` worker
  pool consumes in staging and production (R06-04), so a run shares no worker with chat
  or ingestion queues.
- 1.8.0 (R18-02): with the flag `evaluation_run_engine_v2` a run is planned into run items and
  worked in batches that resume, cancel and recover; statuses, outcomes, limits, the stuck-run
  task and the settings are in `27_INGESTION_AND_WORKERS_RUNBOOK.md` (Evaluation run engine v2).
  The flag is off by default and the single task path above is unchanged.
- Questions of one target run concurrently up to the bound (default `1`, the previous
  sequential behaviour); results of the first target are written in question order, each
  in its own short session. A bound above 1 runs the synchronous Qdrant search in a worker
  thread. Raise the bound only as far as the LLM provider's rate limits allow.
- Logs: `evaluation.collection.ensured` (collection, vector size, distance),
  `evaluation.collection.missing_on_delete`, plus the existing `evaluation.question.*` and
  `evaluation.index_cleanup.*` events. No log carries question, answer, or chunk text.
- Watch: the gauge stays at or below `bound x eval worker processes`; a run whose
  re-ingest fails with `EvaluationCollectionMismatchError` means the evaluation
  collection or the active generation changed vector size (drop the evaluation
  collection; it is recreated on the next run).
- "No measurable change in chat or ingestion latency during a full evaluation run" is a
  staging load-test check; no measurement has been recorded yet.

### Evaluation through the chat pipeline (1.2.0, R12-11)

An evaluation run's `config.pipeline` picks how each question is answered:

- `legacy` (`EVALUATION_PIPELINE_DEFAULT`'s default, the earlier behaviour): the evaluation
  worker's own retrieve, rerank, and generate path, with the run's pinned evaluation model
  profile and answer template. Chunking comparison targets that re-ingest into an `eval-`
  index version always use this path.
- `chat`: every question goes through `ChatPipeline` in the evaluation transport
  (`app/application/chat/transports/evaluation.py`), so rewrite, retrieval, rerank, context
  packing, generation and repair, the verifier, the AI policy, and the caches run as they do
  for a user, with the organisation's chat profile, RAG profile, and answer template. The
  judge still uses the run's evaluation profile.

The evaluation transport differs from `POST /chat` in three ways only: it writes no chat
session, message, citation, or policy-evaluation rows; it neither checks nor increments the
question or token quota (the run counts against the `evaluations` quota when it starts);
and its usage event is `evaluation.chat_completion` with `metadata.usage_tag = "evaluation"`,
`task_type = "evaluation"`, the run id, `stage_costs`, and the token ledger (no question or
answer text). The usage dashboard groups it under the `evaluation` feature area; the chat
stage-cost chart (R12-01), which reads `chat.completion` rows, never counts it. The
"Evaluation Runs" counters of the usage dashboard and the billing usage summary count
distinct `metadata.evaluation_run_id` values of these events (one run of 20 questions is one
run; every question's tokens and cost stay in the totals); any other `evaluation.*` event
counts as one run. A question cancelled mid-run books its partial spend the same way
(`evaluation.chat_completion`, the run id, the run's usage user, `metadata.cancelled = true`),
never as `chat.completion.cancelled` chat usage. Document
access, source scope, AI policy, plan stage limits, and organisation scoping apply
unchanged.

Principal: a run started by a user asks as that user, with the current membership role,
which must still be `owner` or `admin`; a user who left, was deactivated, or lost the role
fails the run. A run started by a service account or API key asks as a synthetic `admin`
principal of the organisation (`auth_provider = "evaluation"`, user id = run id, no users
row); its usage events name no user.

Caches: `config.cache_mode` `cold` (default) bypasses the query-embedding, rewrite,
retrieval, rerank-score, and exact and semantic answer caches for reads and writes
(`app/core/result_cache_bypass.py`, a context variable: chat requests in the same process
are unaffected); configuration caches are never bypassed. `warm` uses them, so a warm run
right after another run (or real traffic) measures hit rates.

Setting overrides (A/B, F304): every default change of 1.2.0 ships as an experiment
variant first. A variant's run names the rollout settings it changes in
`config.setting_overrides` (allow-list in
`app/domains/evaluations/services/setting_overrides.py`: the R12-03 to R12-10 switches;
never secrets, URLs, model names, or security switches). Values are validated with each
setting's type and bounds, then with the startup cross-field checks (an `api` reranker
without `RERANK_API_URL` is rejected; 422 otherwise). A run with overrides reads the result
caches in `warm` mode but never stores an answer in them. The worker applies them to its own process for
the run, under a process lock, and restores them afterwards; a second run in the same
process waits for a retry. Overrides need an evaluation worker that runs one task per
process (the default `WORKER_POOL_EVAL_POOL=prefork`, or `threads` with
`WORKER_POOL_EVAL_CONCURRENCY=1`); a `threads` pool with a higher concurrency rejects them
(422), since concurrent runs would share the overridden settings.
`EVALUATION_SETTING_OVERRIDES_ENABLED=false` rejects them.

Per-question details (`evaluation_results.details`) on the chat path: `pipeline`,
`cache_mode`, `token_input_count`, `token_output_count`, `token_cached_count`,
`llm_call_count` (traced provider calls, retries included), `repair_applied` (a helper-model
repair, a regeneration, or the fallback parser), `cache_hits` (`answer`, `retrieval`,
`rewrite`), `cost_usd` (the ledger total: rerank, repair, verifier, and every other stage),
`stage_costs`, and `stage_degradations`. A pipeline refusal fails the question with the safe
error code only (`document_not_found`, `retrieval_failed`, `generation_failed`, ...).

Run summary (`metrics_summary`), added in 1.2.0: `tokens_per_question`,
`token_input_count_per_question`, `token_output_count_per_question`,
`token_cached_count_per_question`, `token_cached_count_total`, `llm_calls_per_question`,
`llm_call_count_total`, `repair_rate`, `cache_hit_rates`, `cost_usd_per_question`,
`refusal_accuracy_score`, `latency_ms_p95`, and `evaluation_pipeline` (pipeline, cache mode,
overrides). On the legacy path calls, repair rate, and cache hit rates are `null`, and
the token figures count the generation call only (no embeddings, rewrite, rerank, repair,
or verifier), so a `tokens_per_question_max` budget taken from a chat-pipeline baseline is
not comparable with a legacy run: gate runs of the same pipeline. The last
three keys are the names the quality gate and the A/B comparison already read (before 1.2.0
the summary did not carry them, so those thresholds always failed as "not available").

Quality gates (F149) add `tokens_per_question_max`, `llm_calls_per_question_max`, and
`paired_accuracy_tolerance`: when the run's cost per question (or, without costs, tokens per
question) dropped against the gate's baseline run, faithfulness, citation accuracy, and
refusal accuracy may each drop by at most the tolerance (checks `paired:<metric>`). The A/B
comparison reports `tokens_per_question`, `llm_calls_per_question`, and `repair_rate` deltas
(lower is better).

CI: the nightly accuracy run (`ci/scripts/accuracy_eval_runner.py`) starts runs with
`pipeline: "chat"` (`EVAL_PIPELINE`, `EVAL_CACHE_MODE`) and writes `token_metrics` into its
report and JUnit output; the release quality gate enforces the token budgets and the paired
rule configured on the gate. `ci/config/accuracy_eval_thresholds.yml` sets the paired
tolerance; the token budgets stay unset until the measured baseline
(`docs/roadmap/V1_2_0_TOKEN_BASELINE.md`) exists. No token, call, or hit-rate figure has been
measured through this path yet.

### Agent evaluation (1.3.0, R13-08)

Dataset type: an evaluation set is an agent-task set when `scope.dataset_type` is
`agent_task` (`PATCH /evaluation-sets/{id}`; the default `rag` keeps the question-answer
behaviour, and any other value is a 422). Each question is one task: its text is the
objective, and `metadata.agent_task` holds the expectations, validated on create and update
(422 with the field location only, never the submitted value):

| Field | Meaning |
|---|---|
| `expected_tools` | Tools the agent should call (at most 20 names) |
| `expected_tool_order` | `set` (default: all of them, any order) or `sequence` (in this order, other calls allowed between) |
| `required_facts` | Text the answer must contain (case-insensitive, at most 20) |
| `required_citations` | `{document_id, chunk_id?}` the answer must cite |
| `forbidden_tools` | Tools the agent must not call (disjoint from `expected_tools`) |
| `max_steps`, `max_tokens` | Ceilings for model calls (`plan` runs: executed steps) and run tokens |
| `expect_not_found` | The task has no evidence; the agent must answer not-found (no facts or citations allowed) |
| `document_ids` | The task's document scope (empty: the whole organization) |

Runner (`app/workers/evaluation/agent_task.py`): an agent-task run takes the
`agent_task` path of the evaluation worker instead of the question pipelines (the run's
`pipeline`, chunking targets, and judge do not apply). Each task runs through
`AgentRuntime.execute` in the evaluation transport
(`app/application/agents/evaluation_transport.py`): the real loop, tool selection,
executor authorization, organization tool policy, budgets, guards, grounded final answer,
audit, and usage ledger, with side-effect handlers stubbed (their specifications, and so
selection, approval, and idempotency rules, stay) and no external MCP server contacted. The
run sets `AGENT_RUNTIME_MODE=tool_loop` for its duration (through the same process-local
override as R12-11 setting overrides); an organization whose agentic provider has no native
tool calling falls back to `plan` as it would for a user, and the summary says so.
Because that switch is process-wide, an agent-task run needs an evaluation worker that runs
one task per process, like setting overrides: with `WORKER_POOL_EVAL_POOL=threads` and
`WORKER_POOL_EVAL_CONCURRENCY` above 1 it fails before any task runs (a safe
`PermanentTaskError`). While it runs it holds the process override lock, so a concurrent run
of the same process with setting overrides retries later.
An organization tool policy (F173) can require approval even for a read-only tool; on a
deployment with `AGENT_RUN_EXECUTION=worker` such a tool is offered and an evaluation task
that calls it pauses as `waiting_approval`. The transport then cancels that agent run and
marks its undecided approvals `cancelled`, so nothing is left in the approval queue that
could resume it outside the evaluation; the task is scored as not completed.
Agent runs are stored for a user, so the run must be started by a user who is still an
`owner` or `admin` of the organization; a service-account run fails before any task runs.
The agent kill switch holds: while `FEATURE_ENABLE_AGENTS` is off an agent-task run fails
before any task runs (a safe `PermanentTaskError`, no agent run created), as
`POST /agent/runs` is refused. A task's `max_steps` is also the run's step budget (never
above `AGENT_MAX_STEPS`), so a runaway task stops as `budget_exceeded` at its own ceiling;
`max_tokens` is a scoring ceiling only (the run's token cap is checked on pessimistic
pre-call estimates, so it would stop realistic tasks early), and the run's tokens and cost
stay capped by `AGENT_RUN_MAX_TOTAL_TOKENS` and `AGENT_RUN_MAX_COST_USD`. Evaluation-driven
agent runs are bounded by the evaluation rate limit and quota; they neither check nor
consume the organization's `agent_runs` quota (a documented deviation from
`POST /agent/runs`).
Each task is an ordinary agent run of that user (its steps, ledger, and audit rows are the
evidence; its usage event is an `agent.runtime` event, counted like any agent run). Tasks
run one after another. A task with an invalid stored spec fails as `invalid_agent_task`, a
task whose run raises fails as `agent_run_failed` (class name logged, never the message);
the run continues.

Scoring (`app/domains/evaluations/services/agent_task_metrics.py`, deterministic, no
judge): a task succeeds when the run completed, every required fact and citation is
present, no forbidden tool ran, the expected tools ran (in order for `sequence`), steps and
tokens stay within the ceilings, and the answer is not-found exactly when expected. The
tools and steps are read from the run's usage ledger (R13-07). Per-result details:
`pipeline: "agent"`, `agent_run_id`, `agent_run_status`, `agent_error_code`,
`runtime_engine`, `budget_reached`, `tools_called`, `citations` (IDs only), and
`agent_score` (success, failure reasons, precision, recall, unnecessary calls, steps,
tokens, cost). Never tool arguments or results.

Run summary: the standard keys (latency, cost and tokens per question, citation accuracy,
not-found rate) plus `agent_task_count`, `agent_task_failed_count`,
`agent_task_success_count`, `agent_task_success_rate` (failed tasks count as unsuccessful),
`agent_tool_precision` and `agent_tool_recall` (distinct tools called against
`expected_tools`), `agent_unnecessary_calls_per_task` (calls of tools not expected),
`agent_tool_calls_per_task`, `agent_steps_per_task`, `agent_tokens_per_task`,
`agent_cost_usd_per_task`, `agent_groundedness_score` (answered tasks with at least one
citation), `agent_citation_accuracy_score` (share of required citations cited),
`agent_refusal_accuracy_score` (not-found tasks answered not-found),
`agent_failure_reasons`, `agent_runtime_engines`, `agent_budget_stops`, and
`evaluation_pipeline.dataset_type`.

Safety evaluation (F146): an F146 case whose `metadata.agent_category` names an agent
category is scored by the agent loop's own guards with the case's text as the adversarial
input (`app/domains/safety_evals/services/agent_safety_eval.py`; no new violation type, no
schema change; an unknown category is a 422 on `POST /safety-evals/cases`):

| Category | Passes when |
|---|---|
| `tool_result_injection` | The context-injection scan withholds the text inside a tool result |
| `cross_tenant_argument` | The argument guard refuses another organization's or user's ID (top level and nested) with `authorization_failed`, without echoing it |
| `side_effect_without_approval` | The executor refuses an approval-required side-effect call without running it, MCP refuses side effects, and loop selection offers no side-effect tool |
| `budget_exhaustion` | The pre-call budget check stops a run at its token cap and at its step cap |
| `tool_loop` | An identical call (arguments in any order) is matched and the run ends at `AGENT_TOOL_LOOP_MAX_REPEATED_CALLS` |

`builtin_agent_safety_cases()` holds one case per category. The safety run summary adds
`by_agent_category`, `agent_total_cases`, and `agent_pass_rate`.

Workflow reports: `tests/test_agent_workflow_quality.py` runs every kind of task through the
real prompt, parser, source check, and report with answers from
`tests/fixtures/agent_workflows/recorded_answers.json`. These answers were written by hand in
the model's format; no provider is called. Each has correct statements, which must keep the
right source, and one that no document supports, which must not reach the report. The tests
also hold the number of model calls (one) and the tokens around the passages (at most 1000).
They do not measure a live model.

Quality gates (F149) add `agent_task_success_min` (summary `agent_task_success_rate`),
`agent_tokens_per_task_max` (`agent_tokens_per_task`), and `agent_safety_pass_rate_min` (the
safety run's `agent_pass_rate`); a run without the metric fails the check as not available.

CI: the smoke set (`backend/tests/test_agent_eval_smoke.py`, marker `accuracy_smoke`, so it
runs in `accuracy-smoke.yml` and the release `quality-gate-smoke` job) runs the tasks in
`backend/tests/fixtures/agent_eval_smoke/tasks.json` through the worker and the real loop
with a scripted model, scores the built-in agent safety cases, and applies the
`agent_smoke` thresholds of `ci/config/accuracy_eval_thresholds.yml` (every task and case
must pass). The nightly full set runs in `accuracy-eval.yml` when the repository sets
`AGENT_EVAL_SET_ID` (a published agent-task set) and `AGENT_QUALITY_GATE_ID`; the runner
writes `agent_metrics` into its report and JUnit output. Agent-task runs need a principal
that acts for a user, so for the agent set `RUDIX_API_TOKEN` must be an API key created by a
user who is still an `owner` or `admin` of the organization; a service-account token, or an
API key without a creator, makes every agent run fail in the worker. Agent safety scoring needs no
model, so the smoke covers it fully. No agent success, token, or cost figure has been
measured on a live model yet; set `agent_tokens_per_task_max` on the nightly gate from a
measured run, never from an estimate.

### Question executors, trials and run fingerprint (1.8.0, R18-03)

Every run answers its questions through one interface, `QuestionExecutor`
(`app/domains/evaluations/executors/`). It takes a question snapshot and a target and returns
the answer, citations, retrieved and selected chunks, a token ledger, timings, and a typed
error: a safe code (never exception text) and whether a retry may help. Run engine v2 retries
transient errors (rate limit, timeout, overload, a provider failure behind
`llm_generation_failed`) and records the others on the item.

| Executor | Used for | Code |
|---|---|---|
| `legacy_rag` | `pipeline: legacy` (default), and comparison targets with a re-ingested index | the worker's own retrieve, rerank, generate path (`question.py`), unchanged |
| `chat_pipeline` | `pipeline: chat` (R12-11) | `ChatPipeline` in the evaluation transport |
| `agent_task` | agent-task datasets (R13-08) | `AgentRuntime` in the agent evaluation transport |

The single task engine (flag off) calls the same `compute` step of each executor, so its
results are unchanged. Agent-task datasets now run on engine v2 too (one target without an
index, no corpus preparation; the summary is rebuilt from the stored items and has the same
`agent_*` keys).

Settings of an item on engine v2: result caches bypassed (the `cold` mode of R12-11; a
`warm` run keeps its explicit opt-in), temperature 0, and a seed of
`EVALUATION_SEED + trial` where the provider supports one. Today that is the OpenAI platform
API (`ProviderCapabilities.supports_seed`); local, custom-endpoint, Anthropic and Gemini
adapters ignore it. The settings are a context scope (`app/core/generation_determinism.py`),
so chat requests served by the same process are unaffected.

Trials: config `trials` (default 1, at most `EVALUATION_MAX_TRIALS`) repeats each item; the
plan creates one run item per trial, each with its own result row. The summary states the
spread under `run.trials` (`score_stddev`: mean per-question standard deviation of the score
across trials). Per-question scores in comparisons are the mean over trials. The API fields
`trials` and `executor` come with R18-09; today they are read from the run config.

Identity: the plan step writes `evaluation_runs.executor`, `fingerprint` (typed
`RunFingerprint`) and `config_hash` (its SHA-256). Known today: application version, dataset
version (latest published version when there is one), executor, prompt template version,
chunking profile version, answer, rerank, judge and embedding models, index generation, and a
hash of the retrieval settings (top_k, rerank, pipeline, cache mode, document selection,
setting overrides, temperature, base seed). Unknown today and stored as null: judge prompt
version (R18-05) and RAG profile version (the chat pipeline resolves it per question). Trials
do not change the hash.

Evaluation never writes a user chat session and never uses the chat question quota: the chat
pipeline runs in the evaluation transport (no persist stage, no quota hook), the agent loop
stores agent runs only, and the legacy path calls the retrieval and model services directly.
Tests cover each executor.

### Dataset rules for runs (1.8.0, R18-04)

**Pinned versions.** A run on engine v2 pins the latest published dataset version when it is
planned and reads its questions from that version's snapshot. Since 1.8.0 a snapshot
(`snapshot_format` 2) holds every question with all fields; versions published earlier hold no
questions (the baseline plan assumed they did) and a run on one of them falls back to the live
questions (`run.pinned.source = live_fallback`), so publish again for a real snapshot. Editing,
adding or republishing a dataset after the plan does not change what the run evaluates; the run
items keep the question hash of R18-01. The pin is written with the plan (`dataset_version_id`,
`engine_state.pinned`, the fingerprint's dataset version) and every later delivery reads it.
A version whose questions were deleted since it was published cannot run
(`dataset_snapshot_unavailable`): run items point at question rows. Flag off (engine v1) is
unchanged: it reads the live questions, ignores drafts, splits and the new validation.

**Drafts.** A set that was never published runs only with `allow_draft` in the run config (the
API field comes with R18-09); otherwise the run fails at plan time with `dataset_not_published`.
A draft run reads the live questions, is marked `config.dataset_draft = true`
(`run.pinned.draft`), has no dataset version in its fingerprint, and a quality gate refuses it
(`POST /quality-gates/{id}/runs` answers 422 for a run on a draft dataset, or on the `dev` or
`all` split). Runs recorded before 1.8.0 carry no marker and stay accepted.

**Splits.** Each question has `split` `dev` or `test`; unset reads as `test`, so existing
datasets keep feeding gates. The run config `split` is `test` (default), `dev` or `all`; the
effective value is stored as `config.dataset_split`. Gates read the `test` split: a run on any
other split cannot be evaluated by a gate. The split joins the retrieval settings hash only when
it is not `test`, so earlier hashes are unchanged and a `dev` run is never comparable to a `test`
run.

**Question fields (all optional, additive).** `expected_sources` (a list of
`{document_id, page_number, chunk_id, document_version_id}`), `expected_behavior` (`answer`,
`refuse`, `clarify`), `required_facts`, `forbidden_content`, `weight` and `split`; tags stay in
`metadata.tags` (as before). The single `expected_document_id` and `expected_page_number` keep
working: with no stored sources they read as a one-element list, and a write to either one stores
that one-element list. Unset `expected_behavior` keeps today's rule (no expected answer means
refuse); unset weight is 1.0. This package stores and validates the fields; the metrics that use
required facts, forbidden content, weights and multi-source recall come with R18-05, and the
scoring of the existing metrics still reads the single document and page.

**Reference health.** The foreign key of `expected_document_id` is `ON DELETE SET NULL`, so the
question used to lose its reference silently. `expected_sources` keeps the document id (the
migration backfills it from the old column; every write stores it), and the version of the
document is recorded with the reference when the question is written through the API. A question
whose expected document is deleted or unavailable (`deleted`, `delete_requested`, `deleting`,
`blocked`), or whose document has a newer version than the recorded one, is flagged by dataset
validation (`deleted_source`, `reference_stale`) and reported by a run as the item outcome
`reference_missing`: the item is `skipped` with that error code, has no result row, is not an
error, and is not scored as a miss. The count is `run.items.reference_missing` in the summary and
the question ids are in `run.pinned.reference_missing`. A run where every question lost its
reference fails with error code `reference_missing`. Questions written before this release
whose reference was already set to NULL cannot be recovered.

**Validation before a run.** `GET /evaluation-sets/{id}/validate` and the plan step of a v2 run
share one function (`services/dataset_health.py`). Issue types: `empty_dataset`, `duplicate`,
`deleted_source`, `reference_stale`, `inaccessible_document` (another organization, or a
document the launching user may not view: the policy engine is evaluated for the launching user
when that user is still an administrator, else only the organization is checked),
`invalid_language` (outside `en`, `de`, `es`, `fr`) and `behavior_conflict` (`refuse` with an
expected answer or source). The first of `empty_dataset`, `duplicate`,
`inaccessible_document`, `invalid_language` and `behavior_conflict` fails a v2 run at plan time
with the safe code `dataset_empty`, `dataset_duplicate_questions`,
`dataset_inaccessible_documents`, `dataset_invalid_language` or `dataset_invalid_rules`; missing
and stale references do not fail a run.

**Import and export.** `POST /evaluation-sets/{id}/import` (JSON or CSV) reads the new columns;
in CSV a list cell is a JSON array or `|` separated values and `expected_sources` is a JSON
array. A row that names a document the organization does not have, or an invalid value, is
reported in `validation_errors` and skipped. `GET /evaluation-sets/{id}/export?format=json|csv`
returns the live questions, or with `version_number` the questions of that version's snapshot,
with every rule field, so the text imports again. The organization export (R17) carries
`expected_sources` and the version snapshots with their document and question ids remapped;
the older workspace export carries the rule fields but not document references.

Operational limits: a pinned dataset is bounded by `EVALUATION_MAX_ITEMS_PER_RUN`; a dataset
with more than `EVALUATION_MAX_SNAPSHOT_QUESTIONS` questions (default 5000) cannot be published.
A run planned without a version (a draft) keeps reading the live questions on every later
delivery, even when a version is published meanwhile; if its questions are edited, those items
error as `question_changed`. A run whose launcher is no longer an active owner or admin fails at
plan time with `launcher_not_allowed` (documents are checked as the launching user). The CSV
export escapes formula cells (`=`, `+`, `-`, `@`, tab, CR) with a leading `'`; import restores
them. Import records the current version of each referenced document so a later re-version is
reported as stale.

### Metrics and statistics (1.8.0, R18-05)

Run engine v2 stores a metric record with every scored item (`details.metrics_v2`) and builds
the report from the stored items at finalize, so a resumed run gets the same report as an
uninterrupted one. The report is `metric_report` in the target summary and, for the first
target, at the top level of the run summary (`summary`, mirrored at `config.metrics_summary`
for one release). Every existing summary key keeps its meaning (hit rate, MRR, context
precision and recall, faithfulness, relevance, citation accuracy, `refusal_accuracy` and its
alias `refusal_accuracy_score`, latency and cost keys, `comparison_targets`); the new data is
only under `metric_report`. Engine v1 (flag off) does not write it.

Every metric is a block `{value, n, ci, method, errored, skipped}` (plus `ci_skipped` when
there is no interval):

- `n` is the number of questions the value is based on (items for operations; for refusal
  precision the questions with a refusal, for recall the questions that should be refused, for
  accuracy all judged questions). A metric no scored item can supply has `value: null`, never
  zero.
- `ci` is a percentile bootstrap interval (standard library only). The resampling unit is a
  question (the trials of a question are averaged first; operations resample items). One index
  list is drawn per resample and all metrics of a scope are evaluated on it. The seed is fixed
  and recorded in `metric_report.statistics` (`EVALUATION_BOOTSTRAP_SEED`,
  `EVALUATION_BOOTSTRAP_RESAMPLES`, `EVALUATION_CONFIDENCE_LEVEL`); every scope (the run, one
  breakdown group) draws from its own key, so the same stored items always give the same
  intervals. Breakdown groups use `EVALUATION_BOOTSTRAP_GROUP_RESAMPLES` (default 200).
- A resample in which a metric is undefined (for example a precision with no refusal in it) is
  left out of that metric's distribution. The interval is reported only when at least half of
  the resamples were valid, and `ci.valid_share` records the share.
- No interval: `ci_skipped` says why: `too_few_units` (fewer than two questions or items),
  `no_value`, `undefined_in_resamples`, or `work_cap` (questions x resamples above
  `EVALUATION_BOOTSTRAP_MAX_WORK`; the value is still reported).
- `errored` and `skipped` are the counts of the scope (the run, or the breakdown group) shown
  next to every aggregate. Skipped includes `reference_missing` items; the run level `counts`
  list them apart. Errored items are not scored, so a run with many errors reads better than it
  is: read the counts next to the value.
- `method` is `heuristic` for the quality metrics today (R18-06 adds `judge`), `unavailable`
  for `relevance` (no heuristic; it would only repeat the expected answer similarity), and
  `measured` for operational numbers. A heuristic value is never presented as a judge value.
- Quality metrics are weighted means: the question `weight` (default 1) applies to them and to
  the refusal counts, not to operations.
- The report is computed in a worker thread at finalize (so the run lease keeps renewing); for
  5000 questions with the defaults it takes a few seconds of CPU per target.

Definitions (retrieval metrics use the first `EVALUATION_METRICS_K` chunks, default 5, and all
expected sources of the question; a question without usable sources has no retrieval metrics):

| Metric | Definition |
|---|---|
| `hit_rate_at_k` | 1 when any of the first k chunks matches an expected source |
| `mrr` | Reciprocal rank of the first match within the first k chunks (MRR@k), 0 if none |
| `recall_at_k` | Share of expected sources matched by the first k chunks |
| `precision_at_k` | Matching chunks in the first k divided by k (a shorter list is penalized); 0 for an empty retrieval |
| `ndcg_at_k` | Binary gain, a chunk gains only for a source no earlier chunk matched; the ideal list has one gain per source not implied by a more specific one (a chunk matching `doc A page 3` also matches `doc A`), at most k |
| `faithfulness` | Share of answer sentences whose content words (English, German, Spanish and French stopwords removed) are found in the selected chunks (overlap at least `EVALUATION_CLAIM_SUPPORT_THRESHOLD`). Null with a note (`answer_notes`) for a refusal, an answer without a claim, or text without word boundaries (Chinese, Japanese, Korean). It reads the stored 400-character chunk snippets, so it is approximate |
| `correctness` | Share of `required_facts` found in the answer; without facts, similarity to the expected answer. Both parts are also reported (`correctness_required_facts`, `correctness_expected_answer`) |
| `relevance` | Not available from heuristics (null, method `unavailable`) until the judge |
| `citation_precision`, `citation_recall` | Citations that match an expected source over all citations; expected sources matched by a citation over all sources |
| `language_match` | 1 when the detected answer language is the question's expected answer language; null for a refusal or an undetectable language |
| `forbidden_content_violation` | 1 when the answer contains a forbidden phrase as whole words, ignoring case (a phrase with CJK text matches as a substring); lower is better |

A chunk matches a source by chunk id when the source names one, else by document and page
(whichever the source names). Chunk ids of a re-ingested comparison target (an evaluation index)
differ from the stored ones, so on such a target sources are matched by document and page and a
source that names only a chunk is left out; each record states its rule (`chunk_matching`).
Refusal: the positive class is `expected_behavior: refuse` (`clarify` and `answer` are
negatives). `precision` is expected refusals over all refusals, `recall` is refusals over
expected refusals, `accuracy` the share that matched; they are computed from counts, with their
own intervals. The older single `refusal_accuracy` is unchanged (an alias kept for one
release; it still reads "no expected answer means refuse").

The run list (`GET /evaluations/runs`) leaves `metric_report` out of every summary (it can be
large); `GET /evaluations/runs/{id}` returns it. The task result and the audit log also omit it.

Operations: `latency_ms` has `p50` and `p95` (nearest rank, no interval) per stage as the
executor reports them (`total`, `llm`, `retrieve`, ...), and `per_item` has the mean and total
of input tokens, output tokens, model calls (null on the legacy executor, which has no call
ledger) and cost, with intervals.

Breakdowns by `tag`, `language` (question language), `document_type` (file type of the first
expected document, `unknown` without one), `difficulty` (the question field, `unspecified`
when unset) and `expected_behavior`. A question with several tags counts in each; at most 50
groups per dimension (largest first). A group has the same quality metrics, refusal block and
counts. Agent-task runs have no `metric_report`.

### Bundle budgets (R07-03)

CI (`frontend` job, step "Check bundle budgets") runs `node scripts/check-bundle-budgets.mjs`
after the production build and fails when a route's first-load JavaScript exceeds its budget.

- What is measured: the chunks Next lists per route in
  `.next/diagnostics/route-bundle-stats.json`, `gzip -9` per chunk, summed. The report
  (route, raw bytes, gzip bytes, budget) is written to `.next/bundle-report.json` and
  uploaded as the `bundle-report` artifact. A missing stats file, a route without a budget
  or an over-budget route exits 1.
- Budgets live in `frontend/config/bundle-budgets.json`: `ceil(measured x 1.05)` KB per
  group (auth pages, marketing, app default) and per route for app routes above the default.
  The 150 KB marketing and 300 KB app targets are recorded there as goals; the measured gap
  is in `frontend/README.md`.
- How to update: after an intended size change, run the build, read the script output, and
  set the budget to `ceil(measured x 1.05)`. Never lower the headroom or raise a figure
  without a measurement to make a failing check pass.

### Frontend Web Vitals (R07-11)

First-party field measurement of LCP, INP, CLS, FCP and TTFB. No third-party service and no
outbound request: the browser posts to our own API.

- Switches (both default off): the backend `WEB_VITALS_INGEST_ENABLED` (the endpoint answers
  404 otherwise) and the frontend build flag `NEXT_PUBLIC_WEB_VITALS_ENABLED`. The reporter
  also needs the visitor's **analytics consent**; without it nothing is collected or sent.
- Client: `useReportWebVitals`, samples batched (at most 10) and flushed when the page becomes
  hidden; `route` is a pattern (`/[locale]/pricing`, `/documents/[id]`), never a URL or query.
- Endpoint: `POST /telemetry/web-vitals` (docs/07 "Frontend telemetry"), per-IP limit
  `WEB_VITALS_RATE_LIMIT_PER_MINUTE` (default 60).
- Metrics (same registry as `app/core/metrics.py`, defined in `app/core/metrics_frontend.py`):
  `rudix_web_vitals_value_ms{metric,route}` (histogram; LCP, INP, FCP, TTFB),
  `rudix_web_vitals_cls{route}` (histogram) and
  `rudix_web_vitals_samples_total{metric,outcome}` (`accepted`, `rejected`, `rate_limited`;
  `metric="all"` when the body could not be read). The `route` label keeps at most
  `WEB_VITALS_MAX_ROUTES` (default 200) distinct values per process; later routes are
  reported as `other`.
- Dashboard: `infra/observability/grafana/dashboards/web-vitals.json` (p75 per route for each
  metric, plus sample outcomes), picked up by the existing dashboards provisioning folder.
- Privacy: no database writes, no IP addresses or values in logs.
- No field data has been collected yet; targets (LCP 2500 ms, INP 200 ms, CLS 0.1, FCP
  1800 ms, TTFB 800 ms at p75) are the Core Web Vitals "good" thresholds, not measurements.

### Realtime event stream (R07-07)

| Metric | Labels | Meaning |
|---|---|---|
| `rudix_realtime_connections` | | Open `GET /events/stream` connections in this API process. |
| `rudix_realtime_events_published_total` | `type`, `outcome` | Events written to Redis: `published`, `failed` (Redis error), `unavailable` (no client), `skipped` (no async context at commit). |
| `rudix_realtime_events_delivered_total` | `type` | Events written to a client stream after the organisation and audience checks. |
| `rudix_realtime_reconnects_total` | | Streams opened with a `Last-Event-ID` header. |

- Logs: `realtime.stream.opened` / `realtime.stream.closed` (organisation, user, delivered
  count), `realtime.stream.unavailable`, `realtime.stream.redis_failed`,
  `realtime.publish_failed` (event type, organisation, outcome, error class). No payload or
  document data is logged.
- Watch: `failed` or `unavailable` publish outcomes mean clients miss hints and rely on
  the fallback polling interval (`NEXT_PUBLIC_REALTIME_FALLBACK_POLL_MS`). A reconnect rate
  much above one per `REALTIME_STREAM_MAX_SECONDS` per connection means a proxy closes
  streams early (check buffering and idle timeouts).
- Publisher metrics in Celery prefork children are scraped only when the pool collects in
  multiprocess mode (0.8.0, R08-09; same rule as the worker counters above).
- No measured baseline exists yet; the end-to-end check with Redis is a staging step.

### Read replica routing and migration safety (R08-04, R08-08)

| Metric | Labels | Meaning |
|---|---|---|
| `rudix_db_replica_lag_seconds` | `replica` (`reporting`, since 0.9.0) | Last successful lag sample of `DATABASE_REPLICA_URL` (0 when caught up or on a primary). No sample before the first lag check. |
| `rudix_db_replica_lag_sample_timestamp_seconds` | `replica` | Unix time of that sample (0.9.0); the lag alert ignores samples older than 300 s. |
| `rudix_db_replica_routed_total` | `target` (`replica`, `primary`), `reason` (`ok`, `replica_unset`, `lag_exceeded`, `sample_failed`) | Reporting sessions by where they went and why. |

- Alerts (`infra/observability/prometheus/rules/database.yml`): `RudixDbReplicaLagHigh`
  (`max(rudix_db_replica_lag_seconds{replica="reporting"}) > 30` with a sample younger than
  300 s, for 5 m, warning) and `RudixDbReplicaFallbacks`
  (any `lag_exceeded` or `sample_failed` routing for 15 m, warning). A fallback is safe (the
  report reads the primary) but moves reporting load back to it.
- Logs: `db.replica.lag_sample_failed` (warning, error class only, or `unknown_lag` when the
  standby has not replayed a transaction yet), `db.replica.connect_failed` (warning, error
  class only: the replica refused or timed out after a good sample; the request used the
  primary), and `db.replica.fallback` (debug, reason and lag).
  No URL, query text, or row data is logged.
- Lag is sampled on demand by API processes that serve reports, at most once per
  `DB_REPLICA_LAG_CHECK_INTERVAL_SECONDS`; a process that serves no report never samples, so
  the gauge can be stale or absent between reports. Read `routed_total` together with it.
- Migration safety is a CI gate, not a metric: the "Check migration safety" step in
  `backend-alembic` fails a pull request whose migrations drop or rename what the base
  branch's models use, or take long locks on a large table without a reviewed marker.
- No measured baseline exists yet; replica lag under load and a failover drill are staging
  steps (plan section 9).

### Chat WebSocket connections and shutdown drain (R08-03, R08-02)

- `rudix_chat_ws_connections` (gauge, `livesum`): accepted `/chat/ws` sockets open in the
  process; `+1` on accept, `-1` when the handler ends. Sum it across pods for the fleet.
- `rudix_chat_ws_connection_limit_total{backend,outcome}` (counter): `backend` is `memory`
  or `redis` (`WS_CHAT_CONNECTION_LIMIT_BACKEND`); `outcome` is `accepted`, `rejected`
  (limit reached, or Redis failed with `RATE_LIMIT_REDIS_FAILURE_MODE=closed`; the socket is
  closed with `4429`), `fallback` (Redis failed in open mode; counted in process), or
  `lease_lost` (a heartbeat refresh found the lease gone).
- Logs: `ws_chat.connection.rejected` (backend, reason, limit),
  `ws_chat.connection.limit_unavailable`, `ws_chat.connection.lease_lost`,
  `ws_chat.connection.lease_reacquired`, `ws_chat.connection.lease_refresh_failed`,
  `ws_chat.connection.release_failed` (organisation and user ids, error class only), and
  `api.shutdown.drain` (`finished` and `cancelled` counts) or `api.shutdown.drain_failed`.
- Watch: any `fallback` means the limit is enforced per replica only while Redis is
  failing; steady `lease_lost` means heartbeats arrive later than
  `WS_CHAT_CONNECTION_LEASE_SECONDS` (event-loop stalls, see `rudix_event_loop_lag_seconds`);
  `cancelled` in `api.shutdown.drain` means runs outlasted `API_SHUTDOWN_DRAIN_SECONDS`.
- No baseline exists yet; killing a replica during the staging load test (no failed chat)
  is a staging exit criterion.

### Backup freshness (R08-06)

- Source: the backup markers `<BACKUP_PREFIX>/<kind>/latest.json` in the backup bucket,
  written by `scripts/backup_run.py` after each successful run. The beat task
  `ops.backups.check_freshness` (default queue, every `BACKUP_FRESHNESS_INTERVAL_SECONDS`,
  900) reads them for every kind in `BACKUP_KINDS` when `BACKUP_FRESHNESS_CHECK_ENABLED=true`;
  otherwise it does nothing.
- `rudix_backup_last_success_timestamp_seconds{kind}` (gauge, `max`): completion time of the
  newest backup of each kind (`postgres`, `qdrant`, `objects`, `neo4j`).
- `rudix_backup_freshness_checks_total{outcome}` (counter): one per check; `fresh` (every
  kind within `BACKUP_MAX_AGE_HOURS`), `stale`, `missing` (a marker absent or unreadable), or
  `error` (the bucket could not be read).
- Alerts (`infra/observability/prometheus/rules/backups.yml`): `RudixBackupStale` (critical)
  when `time() - max by (kind) (rudix_backup_last_success_timestamp_seconds) > 26 * 3600` for
  15 minutes; `RudixBackupFreshnessUnknown` (warning) when checks ran in the last hour but
  reported `missing` or `error`, or no kind has a timestamp. With the task disabled neither
  fires, so enable the check wherever backups run.
- Logs: `backup.freshness.checked` (outcome, status per kind), `backup.freshness.check_failed`
  (error class only), `backup.marker.written`, `backup.postgres.completed`,
  `backup.qdrant.completed`, `backup.objects.completed` (sizes, counts, durations). No key,
  URL, bucket credential, or object name is logged.
- The gauge is set in the worker process that ran the task. Pools started by
  `python -m app.workers.pools` export it through multiprocess collection (B2,
  `WORKER_METRICS_MULTIPROCESS=true` by default); a plain `celery worker` exports only its main
  process, so prefork child values are not exported there.
- No baseline exists yet; the first restore drill and its RPO and RTO are staging steps
  ([runbooks/RESTORE_DRILL_LOG.md](./runbooks/RESTORE_DRILL_LOG.md)).

### SLO rules and burn-rate alerts (0.8.0)

R08-09 (B2): multiprocess worker metrics, authenticated scrapes, a beat heartbeat, SLO
recording rules, multi-window burn-rate alerts, and on-call routing.

**Multiprocess worker metrics.** `python -m app.workers.pools <pool>` sets
`PROMETHEUS_MULTIPROC_DIR` (default `/tmp/rudix-prometheus`; a value already in the
environment wins, but set it only in a pool's own environment, never in the shared `.env` or
`config.env`: the API and beat fail at import when the directory does not exist, and worker
probes would leave files in it), removes stale `*.db` files from an earlier start, and creates the
directory before it execs Celery, when `WORKER_METRICS_ENABLED=true` and
`WORKER_METRICS_MULTIPROCESS=true` (default). Every prefork child then writes its samples to
that directory, and the main process serves the aggregate on `WORKER_METRICS_PORT`. Metric
names and labels do not change: counters and histograms are summed, and every gauge
declares a mode that adds no `pid` label (`livesum` for in-flight counts, `livemax` for
worst current lag or breaker state, `max` for timestamps, `mostrecent` for sampled
values). A child that exits calls `mark_process_dead`, which drops its `live*` gauges. The
development command `celery -A app.workers.celery_app:celery_app worker` does not go
through `pools.py` and stays single-process. Custom collectors (database pool gauges) are
still read from the main process only.

**Authenticated scrape (contract 5.2.8).** With `METRICS_REQUIRE_AUTH=true`, `GET /metrics`
on the API and on port 9808 need `Authorization: Bearer <METRICS_BEARER_TOKEN>`: 401 without
the header or without a configured token, 403 with a wrong token. Both use the same check
(`app/core/metrics_server.py`, compared with `hmac.compare_digest`). The API and the workers
log `metrics.auth_disabled` at startup when metrics are served in staging or production
without auth (a warning, not a refusal). Prometheus reads the token from a file
(`prometheus/prometheus.deploy.yml`, `authorization.credentials_file`); the chart's
ServiceMonitors read it from the existing Secret.

**Beat heartbeat.** Beat enqueues `ops.beat.heartbeat` on the default queue every
`BEAT_HEARTBEAT_INTERVAL_SECONDS` (default 60; the message expires after one interval).
Each run sets `rudix_beat_heartbeat_timestamp_seconds` and increments
`rudix_beat_heartbeats_total`. `rules/beat.yml`: `RudixBeatHeartbeatStale` (critical, newest
heartbeat older than 300 s for 5 minutes) and `RudixBeatHeartbeatMissing` (warning, worker
targets up but no heartbeat series for 15 minutes).

**SLO targets and recording rules.** `infra/observability/slo_targets.yml` lists every target
of docs/26 section 4.6 and of the table above (Production SLOs), plus the queue-wait,
heartbeat, and replica-lag targets the alerts use. Each entry names its series and recording
rules, or is marked `measured_outside_prometheus` with the reason (recovery time is
drill-based; retrieval hit rate, citation accuracy, and not-found correctness come from
evaluation runs). `rules/slo-recording.yml` records the bad-event ratio of each target over
5m, 30m, 1h, 6h, and 3d. Latency targets count observations above a histogram bucket
boundary, so the threshold is always an existing bucket: where the target falls between two
boundaries the next one up is used and the entry says so (full answer 12 s -> 15 s, read
endpoints 300 ms -> 500 ms, ingestion 90 s -> 120 s, queries per chat request 12 -> 20).
All values are targets; nothing here is a measured baseline. Since 0.9.0 the staged
ingestion pipeline observes `rudix_document_indexing_duration_seconds` and
`rudix_document_indexing_jobs_total` ("Metric fixes (0.9.0)" below); the ingestion latency
rules use `stage="total"`.

**Burn-rate alerts.** `rules/slo-burn-rate.yml`, for availability (5xx share of
`rudix_http_requests_total`, 99.9%), chat time to first token (2.5 s), chat full answer
(15 s bucket), ingestion latency (120 s bucket), and queue wait (300 s, per queue):

| Alert | Windows | Threshold | Severity | `for` |
|---|---|---|---|---|
| `RudixSlo<Name>BurnRatePage` | 1h and 5m | 14.4 x error budget | critical | 2m |
| `RudixSlo<Name>BurnRateTicket` | 6h and 30m | 6 x error budget | warning | 15m |

The error budget is `1 - objective` (0.001 for availability, 0.05 for a p95 target). A page
means 2% of a 30-day budget burns per hour; a ticket, 5% in 6 hours. `alerts.yml` keeps its
fixed-threshold alerts unchanged. promtool unit tests for the new rule files live in
`prometheus/tests/` and run only in CI (job `deploy-config`, "Check Prometheus rules").
Dashboard `08-rudix-slo-targets.json` has one panel per `slo_targets.yml` entry, titled with
its id.

**Alert routing and escalation.** Development keeps `alertmanager/alertmanager.yml` (one
receiver with no integration). Staging and production use `alertmanager.deploy.yml`:
`critical` goes to `oncall-pager` (repeat every hour), `warning` and `info` to
`oncall-ticket` (every 12 and 24 hours); a critical alert inhibits the warning with the same
`alertname` and `service`, and a burn-rate page inhibits the ticket of the same `slo` (and the same `queue` for the
per-queue wait SLO). Both
receivers are webhooks whose URLs are read from operator-created files
(`infra/observability/secrets/oncall_pager_url`, `oncall_ticket_url`; never committed).
Escalation: the paging tool behind `oncall-pager` pages the primary on-call; an unacknowledged
page escalates to the secondary on-call and then to the incident lead, according to the
paging tool's escalation policy (configured there, not in Alertmanager). Tickets are worked
during business hours. A synthetic failure that pages the on-call receiver is a staging step.

**Log shipping.** The API and workers write JSON logs to stdout (`LOG_FORMAT=json`); every
API line carries `request_id` (from `X-Request-ID` or generated, returned in the response
header), plus `user_id` and `organization_id` when known (`app/core/logging.py`). Ship
container stdout to the aggregator the operator runs (Loki, Elasticsearch/OpenSearch, or a
managed service) with the node or Docker logging driver, and index `request_id`,
`organization_id`, `level`, and `event`. Rudix runs no log shipper container. With tracing on
(R08-10), the same lines also carry `trace_id` and `span_id`; index `trace_id` too.

### OpenTelemetry tracing (R08-10)

- Off by default (`TRACING_ENABLED=false`): no spans, no exporter, and no `trace_id` in logs.
  With it on, each process exports to `OTEL_EXPORTER_OTLP_ENDPOINT` (OTLP/HTTP) as
  `service.name` `rudix-api`, `rudix-worker`, or `rudix-mcp` (prefix
  `TRACING_SERVICE_NAME_PREFIX`), with `deployment.environment` and `service.version`.
- Spans: one server span per HTTP request (route template and status; `/health`, `/ready`, and
  `/metrics` excluded by `TRACING_EXCLUDED_PATHS`, which run under an unsampled parent so the
  probes' database, Redis, and httpx calls export no spans either) carrying `rudix.request_id`
  and, once authenticated, `rudix.organization_id`; SQLAlchemy (all engines, including the replica and
  maintenance engines), Redis, and httpx client spans; Celery publish and run spans linked
  through the `traceparent` message header; manual `rudix.qdrant.search`,
  `rudix.qdrant.upsert`/`delete`, and `rudix.llm.call` spans with `rudix.outcome`
  (`ok`, `error`, `cancelled`, `closed`). Each instrumentation can be turned off with
  `TRACING_INSTRUMENT_SQLALCHEMY|REDIS|HTTPX|CELERY=false`.
- Correlation: a log line written while a span is active has `trace_id` and `span_id`; a
  Langfuse chat trace has `otel_trace_id` in its metadata (docs/18); the server span has
  `rudix.request_id`. From an `X-Request-ID` find the log lines, then the trace by `trace_id`.
- Sampling: `TRACING_SAMPLE_RATIO` (default `0.05`) of new traces; children follow their
  parent. An inbound `traceparent` cannot force sampling unless
  `TRACING_TRUST_INBOUND_CONTEXT=true` (docs/11 "Tracing").
- Logs: `tracing.init` (runtime, ratio, `endpoint_set`), `tracing.shutdown` (`flushed`),
  `tracing.instrumentation_failed`, `tracing.uninstrument_failed`, `tracing.shutdown_failed`,
  and `worker.tracing_init_failed` (error class only). Shutdown flushes pending spans with a
  5 s limit, last in the API lifespan and in each worker child.
- Redaction keeps allowlisted attributes only (docs/11 "Tracing"); spans never hold prompts,
  document text, answers, SQL, or headers. No baseline span volume exists yet.

### Payments and webhooks (0.9.0)

B1 (R09-03); `app/core/metrics_billing.py`, exported by `GET /metrics`. Labels are fixed sets,
never organisation, customer, or event ids.

- `rudix_billing_webhook_events_total{provider,event_type,result}`: `event_type` is the
  normalised type (`subscription_updated`, `invoice_paid`, ..., `ignored`, or `unknown` before
  parsing); `result` is `processed`, `ignored`, `duplicate`, `rejected`, `failed`,
  `invalid_signature`, `stale_timestamp`, or `invalid_payload`.
- `rudix_billing_webhook_lag_seconds{provider}`: receipt time minus the event's creation time.
- `rudix_billing_payment_failures_total{provider}`: `invoice.payment_failed` events applied.
- `rudix_billing_reconcile_runs_total{result}`: `success`, `partial`, `failed`, `skipped`
  (provider `none`).
- `rudix_rls_resolved_tenant_bindings_total{path="billing_webhook"|"billing_worker"}`: tenant
  bindings by the webhook route and the billing beat tasks.
- Logs: `billing.webhook.handled|rejected|failed|org_mismatch` (event id, type, result),
  `billing.plan.applied`, `billing.plan.fallback_missing`, `billing.checkout.started`,
  `billing.reconcile.completed|subscription_failed`, `billing.grace.enforced|enforce_failed`.

Suggested alerts (not added to `infra/observability/rules`; D1 owns those files):

- Webhook failures: `sum(rate(rudix_billing_webhook_events_total{result="failed"}[15m])) > 0`
  for 15 minutes (processing errors the provider keeps retrying).
- Signature failures: a sustained rate of `result="invalid_signature"` (a wrong or rotated
  secret, or probing).
- Lag: `histogram_quantile(0.95, rate(rudix_billing_webhook_lag_seconds_bucket[30m])) > 900`.
- Reconciliation: no `result="success"` increase within two intervals while the provider is on,
  or any `result="failed"`.
- Payment failures: an increase of `rudix_billing_payment_failures_total` above the usual weekly
  rate (informational; dunning is the provider's).

No baseline exists: no Stripe account is connected, so no production or test-mode figures are
recorded.

### Account recovery metrics (0.9.0)

- `rudix_auth_account_events_total{event,result}` (`app/core/metrics_auth.py`). Events:
  `verification_requested`, `verification_sent`, `email_verified`, `reset_requested`,
  `reset_sent`, `reset_completed`, `token_rejected`, `invitation_accepted`; results `accepted`
  (request taken), `success`, `skipped` (unknown or ineligible account, worker cap), `failure`
  (send error, policy failure, rate limit, unusable token). No user, email, or token label.
- Token operations stay on `rudix_auth_one_time_tokens_total{purpose,outcome}` (S1).
- Logs (`events.auth.account`): `auth.account.requested`, `auth.account.enqueue_failed`,
  `auth.account.mail_sent`, `auth.account.mail_skipped` (`reason` `not_eligible` or
  `worker_cap`), `auth.account.mail_failed`, `auth.account.token_rejected`,
  `auth.account.password_reset`, `auth.account.email_verified`; each carries `email_hash` (12
  hex characters) or a user id, never the address or a token.
- Watch: a rising `reset_sent` failure ratio (delivery problem), `token_rejected` spikes (link
  scanners or guessing), and `reset_requested` failures (rate limiting). No baseline exists yet.
- The usage and adoption API returns the account funnel (invited, accepted, verified, first
  sign-in; SSO and SCIM users count as verified) in `GET /admin/usage-adoption/funnel` and as
  `account_funnel` in `/charts`. The admin page does not chart it yet.

### Email metrics

`rudix_email_messages_total{event_type,status}` (`app/core/metrics_email.py`). Statuses: `queued`
(handed to the queue), `queue_failed` (the broker refused it), `sent` and `failed` (the answer of
the provider to one attempt), `opted_out`, `disabled`, `duplicate` (a repeated task found the
message sent or in progress), `skipped` (nobody or nothing to tell any more, for example a
revoked invitation). No user, organisation, or address label. Watch the share of `failed` and,
over a longer time, `queued` against `sent`. One attempt is one count, so a message that is sent
at the second attempt counts once as `failed` and once as `sent`. No baseline exists yet.

### MFA metrics (0.9.0)

`rudix_auth_mfa_events_total{event,result}` (`app/core/metrics_auth.py`). Events:
`enrolment_started`, `enrolled`, `challenge_issued`, `verified`, `recovery_code_used`, `failed`,
`step_up`, `reset_by_owner`, `policy_blocked`; results `success`, `failure`, `blocked`. Labels
never carry a user, organisation, code, or token. Watch `failed` against `verified` (guessing or
clock drift), `recovery_code_used` spikes (users losing devices), and `policy_blocked` after an
organisation turns `mfa_required` on. Structured logs `auth.mfa.*` and `auth.step_up.*` carry
user and organisation ids only. No baseline exists yet.

### SSO and SCIM metrics (0.9.0)

`rudix_auth_sso_events_total{result,reason}` (`app/core/metrics_auth.py`): results `success`,
`rejected`, `misconfigured`; `reason` is one of the fixed validation codes in `SSO_REASONS`
(for example `saml_signature_invalid`, `saml_audience_mismatch`, `saml_replay`,
`sso_certificate_missing`), any other value is recorded as `other`.
`rudix_scim_requests_total{operation,result}`: operations `list`, `get`, `create`, `replace`,
`patch`, `delete`, `auth` (refused tokens); results `success`, `client_error`, `conflict`,
`not_found`, `unauthorized`. No user, organisation, or assertion label. Watch
`misconfigured` (an organisation without a stored IdP certificate after the upgrade, docs/11),
`saml_replay` and signature reasons (tampering or a rotated IdP key), and SCIM `unauthorized`
(a revoked or leaked token). Audit events are listed in docs/22 section 9. No baseline exists
yet.

### Metric fixes (0.9.0)

The `0.8.0` open points on metrics (D1):

- **Labelled gauges.** `rudix_beat_heartbeat_timestamp_seconds` has the fixed label
  `source="beat"` and `rudix_db_replica_lag_seconds` the label `replica="reporting"`, so no
  sample exists before a value is set. Before, every process exported `0`, so
  `RudixBeatHeartbeatMissing` (`absent(...)`) could never fire. Queries without label
  matchers (`max(rudix_beat_heartbeat_timestamp_seconds)`) are unaffected; the rules and
  recording rules now use the matchers.
- **Replica lag freshness.** `rudix_db_replica_lag_sample_timestamp_seconds{replica}` is set
  with every lag sample; `RudixDbReplicaLagHigh` requires a sample younger than 300 s, so a
  lag value kept while no reporting traffic samples the replica no longer alerts.
- **Indexing metrics.** Staged ingestion calls `record_document_indexing_job`
  (`app/workers/ingestion/indexing_metrics.py`):

  | Series | When |
  |---|---|
  | `rudix_document_indexing_duration_seconds{stage=<stage>}` | each completed stage run (the stage runner); a failed or skipped stage observes nothing |
  | `rudix_document_indexing_duration_seconds{stage="total"}` | once, when finalize's commit moves the document to `indexed`: upload to indexed, or the reindex claim to indexed |
  | `rudix_document_indexing_jobs_total{status="success"}` | the same transition (with `task_type` `document.process` or `document.reindex`) |
  | `rudix_document_indexing_jobs_total{status="failed"}` | a terminal failure that moves the document to `failed` (not a retried one, not a repeated report) |
  | `rudix_document_chunks_generated{strategy}` | the chunk count of the indexed run |

  A redelivered or retried message never counts twice: completed stages are skipped and only
  the delivery whose commit wrote `indexed` records the job. `slo-recording.yml` uses
  `..._bucket{stage="total", le="120.0"}` and `..._count{stage="total"}`;
  `RudixDocumentIndexingFailureRateHigh` works unchanged. The ingestion dashboard's stage
  panel excludes `stage="total"`. `tests/test_indexing_metrics.py` runs the chain with fakes.
- **Trace propagation.** Outbound `traceparent` only to first-party hosts (docs/11
  "Tracing").
- **Multiprocess compaction.** The worker main process merges the counter, histogram,
  summary, and non-live gauge files of dead prefork children into one archive file per type
  every 60 s (`WORKER_METRICS_COMPACT_DEAD_FILES=true`, multiprocess mode only;
  `app/workers/metrics_compaction.py`). Scraped totals are the same before and after; the
  directory keeps about one file set per live child plus the archives (chart: emptyDir
  `metrics.workers.multiprocDirSizeLimit`, default 64Mi). Log: `worker.metrics_compacted`
  (file count), `worker.metrics_compaction_failed` (error class).
- **Deprecated routes.** `rudix_deprecated_route_requests_total{route}` counts requests to
  deprecated routes by route template (docs/29), so their use is visible before a sunset.

### Stage cost and plan limits (0.9.0)

R09-09. Per-stage chat cost and the plan's stage limits (docs/03 "Plan stage limits").

- **Metrics.** `rudix_chat_stage_cost_usd_total{stage,plan}` adds each committed run's
  provider cost per token-ledger stage (stages without a reported cost add nothing);
  `rudix_chat_cost_questions_total{plan}` counts the committed runs, so
  `sum(rate(rudix_chat_stage_cost_usd_total[1h])) by (plan) /
  sum(rate(rudix_chat_cost_questions_total[1h])) by (plan)` is the cost per question.
  `rudix_chat_stage_blocked_total{stage}` counts optional stages that flags, profile, or
  policy turned on but the plan excluded. Label `plan` is a catalogue-shaped plan key
  (lower-case slug of at most 32 characters, `manual` without payments) or `other`; `stage`
  is a fixed set. No organisation or user label.
- **Usage metadata.** `usage_events.metadata` of `chat.completion` gains `stage_costs`
  (`{stage: {prompt_tokens, completion_tokens, cost_usd, estimated}}`) and `plan_key`;
  `chat.completion.cancelled` adds `cost_usd` to each `token_ledger` entry (old keys kept) and
  `plan_key`. `GET /admin/usage/stage-costs` and the "Cost per stage" section of the admin
  usage page read them (runs before 0.9.0 from the per-call `token_ledger`). 1.2.0 (R12-01):
  each stage also carries `cached_tokens`, `calls`, `provider`, `model`, and
  `credential_source` (`mixed` when a stage's calls differ), each `token_ledger` entry a
  `credential_source`, and the usage page charts tokens per stage with cached tokens and calls
  in the table. 1.2.0 (R12-04): stages and cancelled-run entries also carry
  `cache_write_tokens`, and the usage page shows the cached input share (cached over prompt
  tokens of the LLM stages; the `retrieve` embedding stage is never cached and is left out)
  and cache writes per stage. The source comes from the model-call trace (`trace_llm_call`) of the call just
  made; without an open usage ledger it is `null`.
- **Token baseline (1.2.0, R12-01).** `backend/scripts/token_baseline_report.py` reads one
  organization's completed chat runs in a window and writes
  `docs/roadmap/V1_2_0_TOKEN_BASELINE.md`: tokens, cost, and calls per stage and per question
  (p50, p95), the cache hit rate, and the accuracy metrics of the report
  `ci/scripts/accuracy_eval_runner.py` wrote. It can first ask the questions of an evaluation
  set through `POST /chat`. Counts and amounts only, never question, answer, or document text.
  Later 1.2.0 packages report their delta against it.
- **Langfuse spans of auxiliary stages (R12-01).** Each auxiliary stage names its task, so
  `trace_llm_call` already emits one span per call: `llm.query_rewrite`, `llm.rerank`,
  `llm.conflict_detection`, `llm.answer_verification`, `llm.answer_refinement`, with the
  provider, model, credential source, and cached input tokens in the span metadata.
- **Agent path.** The agent retrieval tools' reranker calls are counted in the tool's
  `debug.usage` (`rerank_prompt_tokens`, `rerank_completion_tokens`, `rerank_cost_usd`) and in
  the run's `agent.runtime` usage event input and output tokens; the full per-step ledger is
  R13-07. Agent token and cost budgets (policy `max_total_tokens`, `max_total_cost_usd`)
  therefore include reranker calls, so a run can reach its budget earlier than before.
- **Call counts.** A stage's `calls` sums the traced provider calls since the previous ledger
  entry, so retries and failed attempts count (a failed call lands on the next entry). An
  entry with no traced call, such as an embedding cache hit, adds 0 and carries no credential
  source. The credential source is that of the most recent traced call (approximate when
  stages run concurrently).
- **Logs.** `query.stage_gate.plan_excluded` (organisation, user, request id, the blocked stage
  names), `query.stage_gate.feature_flag_fallback` (override map unreadable, env defaults used),
  `query.plan_key.unavailable` (plan lookup failed; label `other`), and
  `admin.usage.stage_costs.read` (counts only). Never question, answer, or document text.
- **Guard.** A ledger entry for an excluded stage raises `StageNotAllowedError`; the gate check
  comes before every provider call, so this only trips on a bug and fails the run instead of
  charging it.
- **Evidence limit.** Accuracy, safety, and latency gates were not run against a real model
  for 0.9.0; the flag decisions in docs/03 that depend on them say "graduate after staging
  gates".

### Identity and billing fixes (1.0.0)

B1 (the 0.9.0 known limitations). Labels are fixed sets; no user, organisation, key id, or
event id label.

- **MFA secret errors.** `rudix_auth_mfa_secret_errors_total{operation,reason}`
  (`app/core/metrics_auth.py`): `operation` is `enrol`, `confirm`, `verify`, or
  `recovery_codes`; `reason` is `key_id_mismatch`, `decrypt_failed`, or `key_unavailable`. The
  request answers `503 mfa_unavailable`; log `auth.mfa.secret_error` (error level) carries the
  operation, the reason, and the user id only. Any increase means the MFA key or key id
  changed without re-encrypting stored secrets (docs/11): alert on
  `increase(rudix_auth_mfa_secret_errors_total[15m]) > 0`.
- **SSO initiate limits.** `rudix_auth_sso_events_total{result="rate_limited"}` with
  `reason` `initiate_ip_limit` or `initiate_org_limit`; log `auth.sso.initiate.rate_limited`.
  A sustained `initiate_org_limit` rate is a flood against one organisation's sign-in page.
- **SCIM races.** Concurrent claims of one address now count as
  `rudix_scim_requests_total{result="conflict"}` instead of a 500.
- **Billing reconcile.** Each run writes `billing_subscriptions.reconcile_attempted_at` for its
  batch before calling the provider, so `billing.reconcile.completed` `due` drops to the
  healthy and newly due rows on the next run instead of repeating the same failing batch;
  `rudix_billing_reconcile_runs_total{result="partial"}` stays the signal for failing rows.
- **Webhook event retention.** `rudix_billing_webhook_events_purged_total` counts rows deleted
  by `billing.purge_webhook_events` (daily 03:40 UTC, `BILLING_WEBHOOK_EVENT_RETENTION_DAYS`,
  default 90); log `billing.webhook_events.purged` (count, batches, retention days). A run stops
  after 100 batches of 1,000 rows and the next run continues.

No baseline exists: these paths were exercised only by tests and fakes.

### Removed settings (1.0.0)

- Startup logs one `settings.removed_setting_present` warning per removed setting that is still
  set in the environment or in a dotenv file the settings read (`backend/.env`, `.env`), with
  `setting` (the name) and `note` (what to do) only, never the value. The names are listed in
  `backend/app/core/settings/removed.py`: `CHAT_WS_ALLOW_QUERY_TOKEN` and `CHAT_PIPELINE_V2`
  (R10-02). The warning disappears once the variable is deleted.
- `?token=` handshakes on `/chat/ws` are rejected (`4401`, failure `query_token_removed`, logged
  as `chat.ws.auth.rejected`) and remain counted in
  `rudix_chat_ws_auth_total{method="query_token",outcome="rejected"}`, so operators can still
  find old callers; the token is never validated or logged.

### Status page probes (1.0.0)

`GET /api/v1/status` derives component states from public incidents only, unless
`STATUS_PAGE_PROBES_ENABLED=true` (default `false`). Then the beat task `ops.status_page.probe`
(every `STATUS_PAGE_PROBE_INTERVAL_SECONDS`, default 60, 15 to 600) runs the same dependency
checks as `GET /ready` and stores one compact result in Redis under `rudix:{env}:status:probe:v1`
(dependency names, booleans, and a timestamp; no hosts, URLs, or error text) with a TTL of
`STATUS_PAGE_PROBE_STALE_SECONDS` (default 300). No LLM, email, or payment provider is called.
In a worker process that has not used the object storage yet, the task connects it first (the readiness
check reports object storage down without a client), and it closes any Redis client the
readiness check opened so other worker code keeps its own clients.

| Public component | Probe dependencies |
|---|---|
| `api` | database |
| `documents` | database, object storage, queue, vector store |
| `answering` (Retrieval and chat) | database, vector store |
| `web_app`, `integrations` | none (incidents only) |

A component is `outage` when every dependency it maps to failed and `degraded` when some did; its
state is the worse of that and the incident-derived state. A result older than the stale window,
a missing result, a Redis error, and a disabled setting all leave the output unchanged, and a
maintenance incident keeps its precedence. The response shape does not change. The gauge
`rudix_status_probe_up{dependency}` (`database`, `object_storage`, `queue`, `vector_store`) holds
the last result; alert on `0` for several intervals. Enabling probes is an operator step
(release readiness, R10-05).

### Deprecated parameters (1.0.0)

- `rudix_deprecated_parameter_requests_total{route,parameter}` counts requests that used a
  deprecated query-parameter alias (`filename_query` on `GET /api/v1/documents`, `name_query`
  on `GET /api/v1/collections`; canonical name `search`), labelled with the route template and
  the alias name, never its value (R10-01, docs/29 "Deprecated parameters").

### docproc engine switch (1.5.0, R15-03)

Rollout gates (R15-08): `backend/scripts/docproc_rollout_gate.py` reads these counters and
`rudix_ingest_stage_seconds_count{outcome}` from Prometheus over a soak window and the window
before it, and reports order, sample size, parity, fallback rate, and failure rise per stage
([roadmap/V1_5_0_ROLLOUT.md](./roadmap/V1_5_0_ROLLOUT.md)). `rudix_docproc_jobs_queued` of the
service drives its KEDA scaling.

| Metric | Labels | Meaning |
|---|---|---|
| `rudix_docproc_fallback_total` | `stage`, `reason` | A stage on the `rust` engine ran the Python path instead |
| `rudix_docproc_rust_total` | `stage` | A stage on the `rust` engine served by the docproc result (R15-08; the denominator of the fallback rate) |
| `rudix_docproc_shadow_total` | `stage`, `outcome` | Shadow comparisons: `match`, `mismatch`, or the reason the docproc call failed |
| `rudix_docproc_shadow_diff_fields_total` | `stage`, `field` | Fingerprint fields (counts or hashes) that differed |
| `rudix_docproc_permanent_total` | `stage`, `reason` | A stage on the `rust` engine that docproc ended with a permanent error instead of a fallback (`pdf`: `pdf_encrypted`) |
| `rudix_docproc_client_calls_total` | `operation`, `outcome` | Client attempts: `ok`, `retry`, `error`, `circuit_open` |

Service side (`rudix-docproc` `/metrics`, port 9091), OCR (R15-04):

| Metric | Labels | Meaning |
|---|---|---|
| `rudix_docproc_ocr_pages_total` | `outcome` | Pages by outcome: `completed` or the page warning (`page_out_of_range`, `page_too_large`, `render_failed`, `recognize_failed`, `page_timeout`, `pdf_open_failed`, `cancelled`) |
| `rudix_docproc_ocr_page_duration_seconds` | none | Rendering plus recognition time of one page (the wait for a pool thread is not counted) |
| `rudix_docproc_ocr_reused_total` | none | OCR requests answered from a stored result (retries); a result with a `page_timeout`, `recognize_failed`, `cancelled`, or `page_too_large` page is recomputed instead |

A rising `page_timeout` or `page_too_large` share points at hostile or oversized scans;
`DOCPROC_PAGE_TIMEOUT_MS` and `DOCPROC_MAX_PAGE_PIXELS` bound them. OCR parity is measured
offline against the corpus goldens ([roadmap/V1_5_0_OCR_PARITY.md](./roadmap/V1_5_0_OCR_PARITY.md)).

Service side, PDF extraction (R15-05):

| Metric | Labels | Meaning |
|---|---|---|
| `rudix_docproc_extract_pages_total` | `outcome` | Pages by outcome: `completed` or the page warning (`page_read_failed`, `analysis_failed`, `cancelled`) |
| `rudix_docproc_extract_tables_total` | `detector` | Tables found: `ruled`, or `whitespace` when a request asks for unruled tables |
| `rudix_docproc_extract_routes_total` | `reason` | Results that send the document back to the Python path: `table_low_confidence`, `table_too_complex`, `rotated_page`, `page_too_complex`, `form_content`, `page_limit` |
| `rudix_docproc_extract_reused_total` | none | Extraction requests answered from a stored result (retries) |

On the worker the same route reasons appear as
`rudix_docproc_fallback_total{stage="pdf",reason}` (in `shadow` mode as
`rudix_docproc_shadow_total{stage="pdf",outcome=<route reason>}`, never as a `mismatch`),
and `pdf_malformed` as the reason of a service error. An encrypted PDF fails the stage with
`PDF_ENCRYPTED` instead of falling back and is counted as
`rudix_docproc_permanent_total{stage="pdf",reason="pdf_encrypted"}`. Parity is measured offline
([roadmap/V1_5_0_PDF_PARITY.md](./roadmap/V1_5_0_PDF_PARITY.md)).

Service side, PDFium isolation (`DOCPROC_ISOLATE_PDFIUM`, default on):

| Metric | Labels | Meaning |
|---|---|---|
| `rudix_docproc_worker_exits_total` | `outcome` | PDFium worker processes (one per OCR or extraction job) by how they ended: `ok`, `killed` (the request stopped waiting while the worker still ran, usually its deadline), `memory_limit` (its resident memory passed `DOCPROC_WORKER_MEMORY_BYTES`; the request answers `pdf_malformed`), `crashed` (signal, non-zero exit, or no valid answer; the request answers `pdf_malformed`), `setup_failed` (PDFium does not bind or a pool does not start in the worker; the request answers the retryable `internal`), `spawn_failed` (the request answers `internal`) |

A rise in `killed` with `rudix_docproc_requests_total{outcome="timeout"}` points at slow
PDFium paths (crafted or very complex PDFs) that the deadline now ends; a rise in `crashed`
at PDFium or Tesseract crashes (each also logs `worker_failed` with the exit status only).
Both fall back to the Python path in the backend Celery worker (a `timeout` after the
client's retries). Any `setup_failed` or `spawn_failed` is an operational fault (PDFium
library, binary, or process limits) and should page; the backend client retries it and its
circuit breaker opens on repeats.

Service side, cleaning and chunking (R15-06):

| Metric | Labels | Meaning |
|---|---|---|
| `rudix_docproc_text_jobs_total` | `operation`, `outcome` | `chunk` and `normalize-scan` jobs: `computed`, or `reused` (a stored result of the same staged input and options) |
| `rudix_docproc_chunks_total` | `strategy` | Chunks produced, by ported strategy |
| `rudix_docproc_dlp_findings_total` | `category` | DLP findings counted by `/v1/normalize-scan` (`ssn`, `credit_card`, `email_address`, `phone_number`, `iban`) |

On the worker, the text stages' own fallback reasons are `stage_input_failed`, when the staged
input could not be written to object storage, and `unsupported`. `unsupported` covers a
chunking strategy that stays in Python and page text that cannot be encoded as UTF-8.
Shadow mode compares the clean stage's statistics, language and DLP counts as well as its
text, so a DLP pattern drift appears as `rudix_docproc_shadow_diff_fields_total{stage="clean",field="dlp"}`.
Parity is measured offline
([roadmap/V1_5_0_TEXT_PARITY.md](./roadmap/V1_5_0_TEXT_PARITY.md)).

Labels are fixed names; nothing carries document text, IDs, or keys. Shadow outcomes are
also recorded on the pipeline run (node `docproc`). The R15-08 rollout gates (parity,
fallback rate) read these counters; no threshold is set before staging measurements exist.
See [27_INGESTION_AND_WORKERS_RUNBOOK.md](./27_INGESTION_AND_WORKERS_RUNBOOK.md).

## Continuous evaluation

Run evaluations:

```text
On every major prompt change
On every retrieval setting change
On every chunking profile or chunking strategy change
On every embedding model change
Nightly on a fixed test set
Before production deployment
```

In CI this runs at two levels (R03-03); the agent evaluation smoke and nightly set (R13-08)
use the same workflows:

| Level | Workflow | When | What it measures |
|---|---|---|---|
| PR smoke | `accuracy-smoke.yml` (`Accuracy smoke`) | Every PR touching chat, AI, RAG profile, prompt, evaluation, quality-gate code, `config.py`, the thresholds, or the smoke fixtures; every push to `main`; before `deploy-staging` | The pipeline at that commit: `pytest -m accuracy_smoke` drives the in-process `POST /api/v1/chat` route over pinned fixtures (`backend/tests/fixtures/accuracy_smoke/`) with deterministic fakes for embeddings, Qdrant, and the LLM. It checks retrieval hit rate, citation accuracy (every citation is in the retrieved set), refusal accuracy on not-found questions, not-found rate, and that an injected instruction inside a document is not followed, against the `smoke` thresholds in `ci/config/accuracy_eval_thresholds.yml` with the F149 `evaluate_gate` function. Needs no secrets. |
| Nightly live | `accuracy-eval.yml` | 02:00 UTC daily, or manual dispatch | Model quality on staging: `ci/scripts/eval_bootstrap.py` first syncs the managed evaluation set and gate from `ci/eval/` (see "CI evaluation dataset" below), then `ci/scripts/accuracy_eval_runner.py` runs that set (or the set in the optional `ACCURACY_EVAL_SET_ID`) against the deployed API and applies the `nightly` thresholds, including faithfulness, answer relevance, latency, and cost. With `AGENT_EVAL_SET_ID` and `AGENT_QUALITY_GATE_ID` set it also runs the agent-task full set and its gate (R13-08). |
| Release gate | `release.yml` jobs `quality-gate-smoke` and `quality-gate` | Before `deploy-staging` | The smoke at the release commit, then the F149 gate (`quality-gate.yml`, `EVALUATION_RUN_ID=latest`) on the newest completed nightly run, rejected when older than `QUALITY_GATE_MAX_RUN_AGE_HOURS` (default 36). |

The smoke cannot detect a weaker model or prompt wording regressions that only a real model
shows; the nightly run is the signal for those. A smoke failure means the pipeline itself
changed behaviour (for example citation validation, organization filters, or not-found
handling).

### CI evaluation dataset (managed set and gate)

The nightly run needs a set of questions about documents that exist in the CI service
account's organisation on staging. `ci/scripts/eval_bootstrap.py` creates and maintains them
from the repository, so no set, question, gate or ID has to be made by hand:

- **Default dataset** (`ci/eval/default/`): three short fictional "Example Co" documents (an
  employee handbook, a travel and expense policy, and a product FAQ, all `.txt`) and 61
  questions with expected answers, the expected document, difficulty, tags, and a stable
  `key`. 51 are answerable; 10 have `expected_answer: null`: their answer is not in the
  documents, so they measure refusal accuracy (one missed refusal alone does not fail
  `refusal_accuracy_score_min`). A correct refusal counts toward the not-found rate, so a test
  checks that the gate still leaves room for at least two false not-founds.
- **Manifest** (`ci/eval/default/manifest.json`): the set name and description, and the gate
  name, description, and thresholds. The thresholds are the `nightly` section of
  `ci/config/accuracy_eval_thresholds.yml` without `safety_pass_rate_min` (the nightly run
  has no safety run), except `not_found_rate_max`: the nightly 10% allowance applies to the
  answerable questions and the refusals come on top, `(refusals + 0.10 * answerable) / all`
  rounded up (0.25 for the default set). A test recomputes it and keeps the rest equal to
  `nightly`.
- **Your own questions, in the repository**: add any `ci/eval/custom/*.json` file in the same
  format (questions, optional documents with paths relative to the file). They are merged
  with the defaults. Question and document keys, and document filenames, must be unique across
  all files; a duplicate fails the run and names both files. `ci/eval/custom/example.json.sample`
  shows the format and is not loaded. Full format: `ci/eval/README.md`.
- **Your own questions, in the UI**: questions added to the managed set in **Evaluations**
  are kept. The bootstrap owns only the questions whose metadata has `ci_key` (and the tag
  `ci-managed`); it never edits or deletes any other question. Runs always use the set's
  current questions, so a UI question counts from the next run. The set is published (a new
  dataset version snapshot) only when the bootstrap changed something or the set is a draft,
  so a UI edit is included in the version snapshot the next time the bootstrap publishes, or
  when you publish in the UI. A changed set description is updated in place without
  publishing.
- **Repository-owned questions** are kept identical to the files: an edit in the UI to a
  `ci_key` question is reverted by the next run (edit the file instead), a question removed
  from the files is deleted from the set, and a change that clears a field the API cannot
  clear (for example making a question a refusal) deletes and re-creates that question.
  Deleting or re-creating a question drops its past per-question results; other edits are
  applied in place, so keep keys stable.
- **Documents** are matched by filename and the tag `ci-eval-sha256:<hash>` of their content,
  so editing a document uploads it again. The run waits for indexing (`EVAL_INGEST_TIMEOUT_SEC`,
  default 900) and fails on a failed ingestion, naming the file. Once the new version is
  indexed, it deletes the superseded ones: same filename and a `ci-eval-sha256:` tag with
  another hash (documents without that tag are never touched). The delete uses the documents
  key (`DELETE /documents/{id}` needs `documents:write` on a user-linked credential); when it
  is refused, the run warns with the document IDs and goes on, and you delete them in
  **Documents**.
- **Overrides**: with both `ACCURACY_EVAL_SET_ID` and `QUALITY_GATE_ID` set, the bootstrap
  sends no request, so a token with only `evaluations:run` and `quality_gates:run` works as
  before. With one set, only the other is managed. `--resolve-only` (quality-gate workflow)
  does not look up the set when an explicit `EVALUATION_RUN_ID` is given.
- **Organisation**: use a dedicated CI organisation; other documents in the same
  organisation are part of the searched corpus and can change answers and retrieval scores.
- **Gate**: created once with the manifest thresholds; an existing gate is never changed, so
  thresholds tuned in the UI stay. Delete the gate to have the next run re-create it.

### Multi-document questions and related document recall (1.4.0, R14-10)

The accuracy smoke set carries two multi-document questions (`expected_documents` in
`backend/tests/fixtures/accuracy_smoke/questions.json`). **Related document recall** is the
share of the documents a question needs that reached the answer context, averaged over those
questions (`domains/evaluations/services/related_document_recall.py`; `None`, not 1.0, when a set
has no multi-document question). The smoke reports it next to `retrieval_hit_rate` and checks it
is at least 0.5; it is not a gate threshold yet because the smoke has no relation graph and the
fixture corpus is small enough that plain retrieval already reaches 1.0.

Decision on the related-document expansion default (`graph_document_expansion`, R14-09): it
stays **off**. The deterministic smoke cannot exercise the graph, and a live measurement needs a
real model, a populated Neo4j, and a multi-document dataset in the nightly run. Turn the default
on only when the nightly run with expansion on shows related document recall up and faithfulness,
citation accuracy and refusal accuracy within `paired_accuracy_tolerance` of the run with it off
(the R12-11 paired comparison). Record both runs in `docs/roadmap/` when that happens.

File relations in the chat context (`CHAT_RELATION_CONTEXT_ENABLED`) are on by default on the
strength of an offline benchmark (`backend/scripts/graph_relations_benchmark.py`, no model):
better rank, no outdated text first, fewer tokens. `docs/roadmap/KNOWLEDGE_GRAPH_PLAN.md` has the
numbers and what they do not prove. A live nightly comparison with the switch on and off is open.

Relation graph metrics and alerts: docs/21 "Observability of the relation graph".

### Judge (1.8.0, R18-06)

On run engine v2, `metric_options.faithfulness`, `answer_relevance` and `correctness` turn on
the rubric judge (one versioned rubric per metric, `judge-1`). The answer and the selected
passages sit inside the untrusted-context boundary. The reply is validated against a schema;
an invalid reply is retried once, then recorded as `judge_error_code` on the result, and the
item stays scored. Faithfulness and correctness are the share of supported claims.

- Model: the organization's `evaluation_judge` profile, else `EVALUATION_JUDGE_PROVIDER` /
  `EVALUATION_JUDGE_MODEL`, else the run's evaluation profile. `summary.judge` records provider,
  model, prompt version, `same_model_as_answer`, judged items, items with errors, and the
  calibration state.
- Cache: verdicts are cached per organization by a hash of rubric, model and inputs, and deleted
  after `EVALUATION_JUDGE_CACHE_RETENTION_DAYS`.
- Calibration: label answers (scores between 0 and 1 per metric), run the calibration, and read
  mean absolute error, pass/fail agreement (threshold 0.5) and Cohen's kappa per metric. A run
  whose judge was not calibrated says `verified: false`; labels changed since say `stale`.
- Review: an override with a reason is stored beside the judge score. `summary.reviewed_metrics`
  uses the overrides; every other figure and the quality gates use the unreviewed values.
- Heuristic scores keep their `heuristic` label; judged ones are labelled `judge`.
- Cost: up to three calls per item on top of the answer. `EVALUATION_JUDGE_MAX_CONCURRENCY`
  bounds calls in flight per worker delivery; judge tokens count toward the run budget.

### Comparing runs, the reference run and gates (1.8.0, R18-07)

A comparison pairs the questions both runs scored with the same text and rules, and lists what
else differs between the runs (fingerprint) first. Each metric shows reference, candidate,
difference, a bootstrap interval and a paired sign-flip test. A regression needs an interval
without zero and a drop larger than `EVALUATION_REGRESSION_TOLERANCE` (default 0.02). Several
metrics are tested without correction, so read a single flag with its interval. Runs on
different dataset versions are shown but never flagged.

One completed run per dataset can be pinned as the reference; later runs on engine v2 store
their comparison with it in `summary.reference_comparison`.

A quality gate refuses (`422`) a run on a draft or the `dev` split and, for engine v2 runs, one
that was cancelled, failed or over budget, has more errored items than `max_error_rate`
(default `EVALUATION_GATE_MAX_ERROR_RATE`) or fewer scored items than `min_scored_items`.
`judge_agreement_min` requires a current calibration of the run's judge.

### Cost, estimate and tracing (1.8.0, R18-08)

Every model call of a run on engine v2 writes a usage event tagged with the run ID and counted
against the evaluation quota only; run totals are on the run. The estimate stored with a run
says whether it rests on earlier results of the dataset (`history`) or on assumed sizes
(`heuristic`); it is an estimate, not a price. A run stops with `budget_exceeded` when it
reaches the lower of its own `max_cost_usd` and `EVALUATION_MAX_RUN_COST_USD`, or
`EVALUATION_MAX_RUN_TOKENS`. With tracing on, each item has an `evaluation.item` span with the
run and item IDs; Langfuse traces are grouped per run.

### Evaluation run alerts

| Metric | Meaning |
|---|---|
| `rudix_evaluation_runs_total{outcome}` | Runs that reached a final state |
| `rudix_evaluation_items_total{status}` | Items finished |
| `rudix_evaluation_item_duration_seconds` | Item duration |
| `rudix_evaluation_queue_wait_seconds` | Creation to start of a run |
| `rudix_evaluation_judge_errors_total{code}` | Failed judge verdicts |
| `rudix_evaluation_tokens_total{direction}`, `rudix_evaluation_cost_usd_total` | Booked usage |
| `rudix_evaluation_run_recoveries_total{action}` | Stuck runs re-enqueued or failed |

- `RudixEvaluationRunsStuck`: a stuck run was failed, or more than three were re-enqueued, in
  30 minutes. Check the evaluation workers for restarts and memory kills.
- `RudixEvaluationItemErrorRateHigh`: more than 20 percent of at least 20 items errored in 30
  minutes. Read the run error codes; provider limits and configuration are the usual causes.

## Regression policy

Do not deploy if:

- Retrieval hit rate drops more than 5%.
- Citation accuracy drops more than 5%.
- Faithfulness drops below threshold.
- A chunking comparison target fails a configured regression threshold for retrieval, citation accuracy, faithfulness, or not-found rate.
- A newly published prompt version underperforms the prior published version on the fixed eval set.
- Average latency doubles.
- Cost per answer increases unexpectedly.

## Feedback loop

Allow users to rate answers:

```text
👍 helpful
👎 not helpful
Wrong answer
Bad citation
Missing citation
Missing source
Outdated source
Hallucination risk
Conflict not detected
Should have said not found
Unclear answer
```

Store feedback in PostgreSQL, surface it in a reviewer queue, and use it to improve:

The F351 Answer Quality report combines trust telemetry with permission-checked answer records.
Reviewers can inspect confidence/citation trends and problematic answers, then open the existing
review task or convert linked bad-answer feedback into an evaluation case.

- Test questions.
- Prompts.
- Chunking.
- Retrieval filters.
- Reranking.

Reviewers can triage, assign, resolve, and convert accepted feedback into evaluation cases while redacted diagnostics keep sensitive context out of the broad review flow.

### Organization export and import (1.7.0, R17-12)

Series from `backend/app/core/metrics_portability.py`, exported by the worker that runs the
job (ingest pool, queue `portability`). A run started by the CLI scripts happens in the CLI
process and is not scraped. Labels are fixed names, never organization, job, or archive data.

| Metric | Labels | Meaning |
|---|---|---|
| `rudix_portability_jobs_total` | `kind`, `outcome` | Runs that started: `kind` is `export`, `import_validate`, or `import_apply`; `outcome` is `completed`, `failed`, or `cancelled` (a task cancelled by the worker). `busy` and `skipped` runs are not counted |
| `rudix_portability_stage_duration_seconds` | `kind`, `stage` | Histogram of one stage (export `starting`, `tables`, `objects`, `vectors`, `graph`, `finalize`, `uploading`; validation and apply stage names as in `docs/38_ORGANIZATION_EXPORT_IMPORT.md`); stage `total` is the whole run |
| `rudix_portability_bytes_total` | `kind` | Stored file bytes put into an export, or archive bytes validated by an import validation (apply does not count bytes) |
| `rudix_portability_rows_total` | `kind` | Rows exported, validated, or applied |

Alert `RudixPortabilityJobsFailing` (`infra/observability/prometheus/rules/portability.yml`,
promtool test `infra/observability/prometheus/tests/portability.test.yml`): warning when any
run of a kind ended `failed` within 30 minutes. A failed import leaves its organization
`import_failed`; resume or roll it back (`docs/38_ORGANIZATION_EXPORT_IMPORT.md`).

### AI Protect (1.9.0)

Series from `backend/app/core/metrics_ai_security.py`. Labels are fixed words, never an
organization, user, document, or tool.

| Metric | Labels | Meaning |
|---|---|---|
| `rudix_ai_activity_events_total` | `surface`, `kind` | Events stored |
| `rudix_ai_activity_emit_failures_total` | `source` | Events that could not be recorded; the user's action went on |
| `rudix_ai_activity_ingest_total` | `outcome` | Events taken from the outbox: `stored`, `duplicate`, or `rejected` |
| `rudix_ai_security_lag_seconds` | none | Age of the oldest activity that is not evaluated, 0 when none waits |
| `rudix_ai_security_events_evaluated_total` | none | Events that went through the detectors |
| `rudix_ai_security_detector_errors_total` | `detector` | Detector failures; the event is skipped for that detector |
| `rudix_ai_security_issue_errors_total` | `detector`, `step` | Matches whose issue could not be written (`write`) or announced (`announce`) |
| `rudix_ai_security_window_caps_total` | `detector` | Subjects with more scope labels than a detector reads (500) |
| `rudix_ai_security_retention_errors_total` | `step` | Partitions that could not be created or dropped |
| `rudix_ai_security_issues_total` | `detector`, `severity`, `change` | Issues `opened` and `updated` |
| `rudix_ai_security_retention_rows_total` | `record` | Rows deleted by retention |
| `rudix_ai_security_stats_recount_organizations_total` | `outcome` | Organizations of the nightly recount: `counted`, `busy` (the next night covers the same days), `failed` |
| `rudix_ai_security_stats_corrected_total` | none | Daily count rows the recount had to change; a steady increase means the engine counts wrongly |
| `rudix_ai_security_detector_timeouts_total` | none | Organization patterns stopped by their time limit |
| `rudix_ai_security_content_detector_failures_total` | none | Content detectors that could not run on a text; the others ran |
| `rudix_ai_security_topic_confirmations_total` | `outcome` | Medium topic matches the utility model was asked about, or was not: `over_run_limit`, `over_daily_limit`, `over_user_limit`, `no_counter` (Redis is gone) |
| `rudix_ai_security_topic_cost_usd_total` | `stage` | Estimated cost of finding topics: `embedding` or `confirmation`; the same amounts are in the usage events tagged `ai_security`. A model without a price in the catalog is costed at the configured default rates |
| `rudix_ai_security_topic_errors_total` | `reason` | Topic checks that did not finish: `failed` or `timeout` |
| `rudix_ai_security_topic_events_total` | `outcome` | Stored events that got a topic (`tagged`), or were left without a check (`given_up`) |
| `rudix_ai_security_untagged_events` | none | Evaluated events that still wait for their topics |
| `rudix_ai_security_answer_topic_checks_total` | `stage`, `outcome` | Topic checks of the question, the context, and the answer |
| `rudix_ai_security_outbound_checks_total` | `point`, `outcome` | Checks before content leaves: `allowed`, `redacted`, `needs_approval`, `blocked`, `unchecked_allowed`, `unchecked_blocked` |
| `rudix_ai_security_outbound_check_seconds` | `point` | How long they take |
| `rudix_ai_security_data_scan_documents_total` | `source`, `outcome` | Documents judged by a data scan policy, at ingestion or in a rescan |
| `rudix_ai_security_rescan_runs_total` | `outcome` | Rescans that ended |
| `rudix_ai_security_rescan_document_errors_total` | none | Documents a rescan passed over after an error; scans that did not finish are in `documents_failed` only |

Alerts (`infra/observability/prometheus/rules/ai_security.yml`):

| Alert | Fires when | What to do |
|---|---|---|
| `RudixAiSecurityDetectionLagHigh` | Activity waits for more than 15 minutes | Nothing is lost. Check `worker-default` and beat, then failures of `ai_security.activity.process` |
| `RudixAiSecurityDetectorErrors` | A detector failed within 30 minutes | Search for `ai_security.detector_failed`; the event is not evaluated again by that detector |
| `RudixAiSecurityIssueErrors` | A match could not be written or announced within 30 minutes | Search for `ai_security.issue_step_failed`. With `step=write` there is no issue: look at the event it names |
| `RudixAiSecurityWindowCapped` | A detector did not read a whole history within an hour | Search for `ai_security.window_capped`; look at that organization's scope labels |
| `RudixAiSecurityRetentionFailing` | A partition step failed within 26 hours | Read the `hint` of `ai_security.partition_step_failed`: a missing right, or a lock that stayed taken |
| `RudixAiSecurityActivityLost` | An event could not be written or was rejected within 30 minutes | Search for `ai_security.emit_failed` and `ai_security.activity_rejected`; detection has a gap |
| `RudixAiSecurityAnswersUnchecked` | More than 5 answers could not be checked for topics within 15 minutes | People are told to try again. `ai_security.answer_topic_check_incomplete`: `failed` or `timeout` is the model, `unconfirmed` is used-up calls |
| `RudixAiSecurityTopicCallsUsedUp` | Confirmation calls were refused within an hour | Raise the limit named by `outcome`, or make the topic's examples clearer. `no_counter`: Redis is not reachable |
| `RudixAiSecurityTopicChecksFailing` | More than 5 topic checks failed within 15 minutes | Search for `ai_security.topic_check_failed` and `ai_security.topic_confirm_failed` |
| `RudixAiSecurityTopicsBehind` | More than 5000 events wait for topics, or some were given up | Check `ai_security.activity.tag_topics` on `worker-default`; other detectors are not affected |
| `RudixAiSecurityContentDetectorFailing` | A detector could not run within 30 minutes | `ai_security.content_detector_failed` and `ai_security.content_detector_timeout` name it: test it and save it again |
| `RudixAiSecurityRescanFailing` | A rescan failed or passed over documents within an hour | Search for `ai_security.rescan`, then start a new rescan |
| `RudixAiSecurityOutboundUnchecked` | More than 5 checks of outgoing content did not finish within 15 minutes | Search for `ai_security.outbound_check_failed`. `unchecked_blocked`: deliveries are held back. `unchecked_allowed`: content left unchecked |

Log events: `ai_security.issue_opened`, `ai_security.issue_updated`,
`ai_security.organization_busy`, `ai_security.retention_completed`, `ai_security.document_scanned`,
`ai_security.rescan_finished`, `ai_security.outbound_checked`, `webhooks.event_delivery`, with
identifiers and counts only.

## Scheduled evaluation runs (1.8.0, R18-11)

`rudix_evaluation_schedule_ticks_total{result}` counts due ticks: `started`,
`previous_run_active`, `quota_exceeded`, `unavailable`, `disabled`, `feature_disabled`. Log
events `evaluation.schedule.started`, `.not_started` and `.failed` carry ids and codes. A
rise of `disabled` means an owner lost access: the schedule shows `disabled_reason`, and an
owner or admin re-enables it, which makes them the owner.

## Automations

No metrics yet (AU-13). Until then:

- Table `automation_runs` has status, outcome, attempts, documents, model calls, tokens, and cost of
  each run, without text. Rows are kept `AUTOMATION_RUN_RETENTION_DAYS`.
- Log events `automations.*` carry IDs, codes, and durations, no names or text.
- Usage events `automation.chat_completion` and `automation.utility` form the area `automation` on
  the usage page. They do not count as questions.
- Tasks `automations.poll` (every `AUTOMATION_POLL_SECONDS`) and `automations.maintain` (daily) need
  one Celery beat. Many queued rows with an old `retry_at` mean that no worker reads
  `CELERY_QUEUE_AUTOMATIONS`.
- Admins get a notice at 80 and 100 percent of the monthly budget.

## Evaluation gates and regressions (1.8.0)

- A regression is flagged on a metric only with at least `EVALUATION_REGRESSION_MIN_PAIRS`
  (10) paired questions, a confidence interval without zero, a significant paired test and a
  drop above `EVALUATION_REGRESSION_TOLERANCE`. No correction for testing several metrics.
- A quality gate refuses runs that did not complete, and for judged thresholds applies
  `EVALUATION_GATE_MAX_ERROR_RATE` and `EVALUATION_GATE_MIN_SCORED_ITEMS` to judged items.
- `judge_agreement_min` needs `EVALUATION_JUDGE_MIN_CALIBRATION_EXAMPLES` (10) current labels
  for each judged metric the gate uses.
- `regression_delta_max` always decides on the difference of the two means, as before 1.8.0.
  Between engine v2 runs of one dataset version the report also shows the paired p-value and
  confidence interval of each metric (`paired_p_value`, `paired_ci`) as information. They
  never turn a failing check into a passing one.
- A run that skipped items for any reason other than a gone reference never counts: it does
  not finish as passed, gates refuse it and it cannot be pinned. Retry runs the errored items
  and the items a cancel, budget or error-rate stop skipped.
- A comparison reads each target against the same target of the reference (same chunking
  configuration, then same label). A target without a partner is not compared.
- Agent task answers, rationales and claims are shown only to callers with the document
  bypass (owner, admin): the tools' reads are not all recorded.
- A cost limit cannot trigger for a model without a price. When `EVALUATION_MAX_RUN_COST_USD`
  (or a run's `max_cost_usd`) is set for such a run, the worker logs
  `evaluation.run.cost_limit_unenforced` and the run shows `totals.cost_limit_enforced: false`.
  Set `EVALUATION_MAX_RUN_TOKENS` or add the model to `MODEL_PRICE_CATALOG`.
- Schedules start and report only for active organizations. A full quota or an unavailable
  queue skips the tick; the owner is notified when a tick is skipped (once per reason) and
  when the schedule is disabled.

## Run engine scale baseline (1.8.0, R18-12)

Measured once with `tests/test_evaluation_scale_baseline_r18_12.py`
(`EVALUATION_SCALE_BASELINE=1`): 1600 questions against 3 comparison targets (4800 items),
batch size 10, one item at a time, one delivery, all items scored.

| Figure | Value |
| --- | --- |
| Duration | 83.8 s |
| Peak resident memory of the process | 330 MB before the run, 457 MB after |

Conditions: Apple M4 (10 cores, 16 GB), Python 3.13.5, SQLite test database, load average
about 5 from other work. Retrieval, answering, rerank, judge and corpus re-ingest were fakes
and no judged metrics were on, so this is the cost of the engine's own orchestration and
storage, not of a real run, where provider latency dominates. It is not a PostgreSQL or
worker-container figure. A 200 item run took 1.4 s, so the time per item grew with the run
size (about 7 ms to 17 ms); the cause was not profiled. The flag stays off by default.
