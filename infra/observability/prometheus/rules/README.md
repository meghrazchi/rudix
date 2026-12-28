# Prometheus rule files (0.8.0)

Prometheus loads every `*.yml` file in this directory (`rule_files` entry
`/etc/prometheus/rules/*.yml` in `../prometheus.yml`; the observability Compose stack mounts
`../` at `/etc/prometheus`). `../alerts.yml` keeps the alerts that existed before 0.8.0.

One owner per file. A task edits only its own file:

| File | Owner | Content |
|---|---|---|
| `backups.yml` | A2 | Backup freshness alerts from `rudix_backup_last_success_timestamp_seconds` |
| `slo-recording.yml` | B2 | SLO recording rules from `infra/observability/slo_targets.yml` |
| `slo-burn-rate.yml` | B2 | Multi-window burn-rate alerts on the recorded SLO series |
| `beat.yml` | B2 | Celery beat heartbeat alert from `rudix_beat_heartbeat_timestamp_seconds` |
| `database.yml` | C2 | Read replica lag alert from `rudix_db_replica_lag_seconds`, only with a lag sample younger than 300 s (`rudix_db_replica_lag_sample_timestamp_seconds`, D1 0.9.0) |
| `graph.yml` | R14-10 | Document relation graph: p95 read latency (F291 ceiling), read failure ratio and sync failure ratio |
| `ai_security.yml` | R19-04 | AI Protect: detection lag, detector errors, issues that could not be written or announced, capped windows, failing partition upkeep, activity that could not be recorded |
| `evaluation.yml` | R18-08 | Stuck evaluation runs and high item error rate from `rudix_evaluation_*` |
| `tokens.yml` | Token efficiency | Average model tokens per chat question and an alert on a sudden rise, from `rudix_chat_question_tokens` |
| `portability.yml` | R17-12 | Failed organization export and import runs from `rudix_portability_jobs_total` |
| `connectors.yml` | connector sync | Runs without progress (`rudix_connector_sync_stalled_runs`) and runs the engine stopped (`rudix_connector_sync_stopped_total`) |
| `storage.yml` | object storage | SeaweedFS down, low on disk, read-only, or failing requests, from its own `SeaweedFS_*` metrics |
| `ingestion.yml` | ingestion throughput | Page worker processes that cannot start or keep ending (`rudix_ingest_page_worker_lost_total`), any page that could not be read (`rudix_ingest_pages_lost_total`), and a sustained embedding rate limit (`rudix_embedding_rate_limited_total`) |

Every file must pass `backend/tests/test_prometheus_rules.py`:

- each `rudix_*` series in an `expr` is exported by the application registry
  (`app.core.metrics.registry`, suffixes `_bucket`, `_sum`, `_count`, `_total`, `_created`
  resolved) or is recorded by a rule in this directory or `alerts.yml`;
- each alert has `labels.severity` and `annotations.summary`;
- no alert or record name repeats across files.

`promtool check rules` and the unit tests in `../tests/*.yml` (`promtool test rules`) run in
CI (job `deploy-config`, step "Check Prometheus rules"); they are not run on a development
machine. The B2 files are derived from `../../slo_targets.yml`;
`backend/tests/test_slo_rules.py` checks that they agree.
