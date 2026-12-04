# v1.5.0 Rollout of the docproc stage engines (R15-08)

How the four CPU-bound ingestion stages move from the Python path to the Rust service
(`docproc`), one at a time, with gates that can be read from Prometheus. Nothing here changes
a default: every engine switch stays `python` until an operator sets it.

Status: the procedure, the gates (`app/workers/ingestion/docproc_rollout.py`,
`scripts/docproc_rollout_gate.py`), the autoscaling, and the deploy wiring are implemented.
The staging soaks, the production switches, and the PDFium measurements are procedures that
have not been run: no staging environment, no Docker, and no PDFium library were available
while this was written, and no number below stands in for them.

## 1. Order and states

Stages move in this order, and a stage takes `rust` only when every earlier stage is already
on `rust`:

| Step | Stage | Setting | Why this position |
|---|---|---|---|
| 1 | OCR | `INGEST_OCR_ENGINE` | About 80% of the baseline's CPU time; gain comes from page parallelism |
| 2 | PDF extraction | `INGEST_PDF_ENGINE` | About 18%; routes risky documents back to Python by itself |
| 3 | Chunking | `INGEST_CHUNK_ENGINE` | Exact parity; `chunk_hash` drives embedding reuse |
| 4 | Cleaning (normalization, language, DLP) | `INGEST_CLEAN_ENGINE` | Under 1% of the CPU time; optional, see section 6 |

Per stage the states are `python` -> `shadow` -> `rust`. `shadow` runs Python as the source of
truth and compares fingerprints (counts and hashes, never text); it can run for all four
stages at the same time. `rust` serves the result from the service and falls back to Python
on any failure, so stopping `docproc` never fails a document
([27_INGESTION_AND_WORKERS_RUNBOOK.md](../27_INGESTION_AND_WORKERS_RUNBOOK.md)).
Rollback of any step is setting the stage back to `python` (or `shadow`) and restarting the
`ingest` pool; documents already ingested are not re-processed and keep their results.

## 2. Gates

Start every soak window after the engine switch (the restart time of the `ingest` pool): the
fallback counter (`rudix_docproc_fallback_total`) carries increases from an earlier shadow
period, and shadow-mode failures are not counted, so a window that spans a switch mixes the
two modes.

`scripts/docproc_rollout_gate.py` reads the counters over a soak window and the window before
it, and exits `1` when any gate fails (`2` when it cannot read Prometheus):

```bash
cd backend
python scripts/docproc_rollout_gate.py --prometheus-url http://prometheus:9090 \
    --matchers 'namespace="rudix-staging"' --window 7d \
    --stage ocr --target shadow --engine ocr=shadow --engine pdf=shadow
```

| Gate | Passes when | Source |
|---|---|---|
| `order` | every earlier stage in the table above is on `rust` (`--engine stage=engine`, repeatable) | operator input |
| `samples` | at least `--min-samples` runs in the window (default 200) | `rudix_docproc_shadow_total` (shadow) or the sum of `rudix_docproc_rust_total`, `rudix_docproc_fallback_total`, `rudix_docproc_permanent_total` (rust) |
| `parity` (shadow only) | `mismatch / (match + mismatch)` is at most the stage limit, and at least one comparison ran | `rudix_docproc_shadow_total{outcome}` |
| `fallback` | runs that did not use docproc are at most `--max-fallback-rate` of the runs (default 0.05) | shadow: every outcome except `match` and `mismatch`; rust: `rudix_docproc_fallback_total` over the rust runs. A permanent error (`pdf_encrypted`) is a real document failure and does not count |
| `failures` | the failed share of ingestion stage runs rose by at most `--max-failure-increase` (default 0.005, absolute) against the previous window of the same length | `rudix_ingest_stage_seconds_count{outcome}` |

Starting limits, to be reviewed by the owner (they are not measured acceptance values):

| Stage | `parity` mismatch limit | Reason |
|---|---|---|
| `ocr` | 0.10 | Tesseract on PDFium pixels can differ from Tesseract on MuPDF pixels; locally 18 of 19 pages were identical and the worst normalized CER was 0.002 ([V1_5_0_OCR_PARITY.md](./V1_5_0_OCR_PARITY.md)). The fingerprint is per document, so one differing page marks the document |
| `pdf`, `chunk`, `clean` | 0.0 | Exact on the corpus; a difference changes chunks or hashes |

`--max-mismatch-rate` overrides the limit for every stage of one run. Read the differing
fields in `rudix_docproc_shadow_diff_fields_total{stage,field}` and the `docproc` pipeline
events of a mismatching document before deciding that a non-zero rate is acceptable.
PDF route reasons (`table_too_complex`, `page_limit`, and the others) are by design a return
to Python and count against `fallback`; read the split in
`rudix_docproc_fallback_total{stage="pdf",reason}` and raise `DOCPROC_MAX_PAGES` to
`PDF_EXTRACTION_MAX_PAGES` first if `page_limit` dominates.

The decision is yours: the script reports, it never switches an engine.

## 3. Procedure per stage

Run on staging first, then each production environment. Record the date, the window, and the
script output in the change record; do not copy numbers into this document unless they were
measured.

1. Prerequisites: the `docproc` profile (Compose) or `docproc.enabled` (Helm) is on, the
   release image is pinned (`RUDIX_DOCPROC_IMAGE`, section 5), `DOCPROC_URL` and
   `DOCPROC_SHARED_SECRET` are set on the workers, and `/ready` of the service is green.
   PDFium must be configured (`DOCPROC_PDFIUM_LIBRARY`) for OCR and PDF; without it the
   service answers `501` and every run falls back.
2. Shadow soak: set the stage (all four may start together) to `shadow`, restart the `ingest`
   pool, and let real traffic run for the window (at least 7 days on staging, or until
   `samples` passes, whichever is later). Run the gate with `--target shadow`.
3. Review: list the mismatches and fallbacks by field and reason; fix or accept each one in
   writing. A stage with an unexplained mismatch stays on `shadow`.
4. Rust soak on staging: set the stage to `rust` (earlier stages already on `rust`), restart
   the pool, and soak for the same window. Run the gate with `--target rust` and the correct
   `--engine` values.
5. Production: repeat steps 2 to 4 with the production Prometheus and namespace; production
   shadow runs only after the staging gates pass for that stage. The environment setting is
   per environment (`.env` or `config.env`), never a code default.
6. Move to the next stage only after the stage's rust soak passes on the environment.

Stop and set the stage back to `python` when `failures` fails, when `RudixCeleryQueueWaitHigh`
stays firing on the `ingest` pool after the change, or when a security report touches the
service ([11_SECURITY_AND_PRODUCTION_CHECKLIST.md](../11_SECURITY_AND_PRODUCTION_CHECKLIST.md),
"docproc threat model").

## 4. Worker pool sizing and autoscaling

The `ingest` pool defaults are unchanged (`WORKER_POOL_INGEST_CONCURRENCY` 2, Helm
`workers.pools.ingest.concurrency` 2; the chart test ties the two together), so an
all-`python` deployment behaves as in `1.0.0`. With stages on `rust` an ingest task mostly
waits for the service, so the pool can run more tasks per process. No concurrency number was
measured here (it needs staging traffic); raise it in steps and watch:

- the queue wait of the `ingest` queues (`rudix_celery_queue_wait_seconds`) falls;
- `rudix_docproc_jobs_queued` stays near zero and the service CPU stays below the
  autoscaling target (otherwise the extra tasks only wait in the service's bounded queue and
  retry on `429`);
- database connections stay inside the budget. Each prefork child holds its own database
  pool, and the chart's `connectionBudget` check counts `concurrency + 1` processes per
  replica, so a higher concurrency needs `config.env.DB_POOL_SIZE`/`DB_MAX_OVERFLOW` or the
  pooler headroom to be re-checked ([28_KUBERNETES_HELM_DEPLOYMENT.md](../28_KUBERNETES_HELM_DEPLOYMENT.md));
- the task time limits still fit: a task now includes the service's queue and request time
  (`DOCPROC_REQUEST_TIMEOUT_MS`), and the worker refuses to start when the budget does not fit.

The service total in flight is `replicas x DOCPROC_MAX_CONCURRENT_JOBS`. OCR threads per job
(`DOCPROC_OCR_THREADS`) times concurrent jobs should not exceed the CPU limit of the pod.

KEDA (Helm, `autoscaling.mode: keda`, `docproc.enabled`): the `rudix-docproc` ScaledObject
(`autoscaling.docproc`) scales between 2 and 6 replicas on two triggers: jobs waiting for a
slot per replica (`sum(rudix_docproc_jobs_queued{<matchers>})`, target 2) and CPU
utilization (target 70%). The Deployment omits `replicas` while KEDA owns the count. The
series comes from the service's `/metrics` port. The chart renders the docproc
ServiceMonitor when `metrics.serviceMonitor.enabled` is on and opens the port to the
monitoring namespace with `networkPolicy.monitoringNamespaceSelector`; only non-Helm installs
(Compose) need an operator-defined scrape job. In `hpa` mode docproc keeps `docproc.replicas`.

## 5. Deploying the image

The release workflow builds, signs, and scans `docproc` already; since R15-08 it also
promotes it with the other images:

- staging passes the digest to Terraform (`TF_VAR_docproc_image`, written as
  `RUDIX_DOCPROC_IMAGE` in the host's `.env` only when set), tags it
  `staging-passed-<sha>`, and records it in the deployment metadata;
- production resolves the staging-passed digest (`verify-staged`), verifies its signature,
  deploys it, and asserts that the released digest equals the staged one, as for `api` and
  `worker`;
- `deploy/scripts/check_deploy_env.sh` requires `RUDIX_DOCPROC_IMAGE` to be set and pinned
  (a tag other than `latest`, or a digest) when `COMPOSE_PROFILES` includes `docproc`. The
  value comes from the env file or from the process environment, where the workflow puts the
  signed digest; a missing value used to show up only as a pull failure from
  `registry.invalid`. `DEPLOY_ALLOW_UNPINNED_IMAGES=true` downgrades it to a warning in
  production, like the other image checks;
- `deploy/scripts/rollback.sh` resolves `<base>/docproc:<tag>` when the tag has one and hands
  it to the remote script as `ROLLBACK_DOCPROC_IMAGE`. A release without a docproc image
  leaves `RUDIX_DOCPROC_IMAGE` unset after the rollback and `rollback_env_rewrite.sh` removes
  `docproc` from `COMPOSE_PROFILES` in the host `.env`, so compose does not try to pull the
  unset image. Set every engine to `python` before rolling back to such a release. Only a
  "tag not found" answer counts as "no docproc image"; any other registry, auth or network
  error fails the rollback before the host is touched, so re-run it;
- `check_deploy_env.sh` validates the process-environment `RUDIX_DOCPROC_IMAGE` (the release
  digest, which Terraform writes after the env file) before an env-file value.

## 6. Results and open decisions

- Local re-measurement on the synthetic corpus (same Apple M4 machine as the baseline) is in
  [V1_5_0_INGEST_BASELINE.md](./V1_5_0_INGEST_BASELINE.md), "After-state (R15-08)". It covers
  recognition, page analysis, and text work; it does not include PDFium reading and
  rasterization or the HTTP and storage hops, which are procedures (PDFium parity tests and
  the Linux throughput tables in the parity documents).
- Cleaning (step 4) is under 1% of the CPU-bound time in the baseline and costs a network hop
  and a staging write per document. Decide with the staging soak whether to switch it at all;
  leaving `INGEST_CLEAN_ENGINE=python` is a valid end state, as is the size threshold from the
  plan's risk table (not implemented).
- Embeddings are a provider call: whether they dominate end-to-end document latency has to be
  read from staging `pipeline_events` (stage `embed`) with real traffic. If they do, the
  Rust work lowers worker CPU but not the wall time per document.
- Targets in the plan (OCR throughput at least 3x on 4 cores, PDF extraction at least 2x)
  are met for recognition on four threads locally (see "After-state (R15-08)" in the baseline), and unmeasured
  for end to end on staging.
- The `cargo audit` finding on `chrono` (R15-07) is still open for the owner.
