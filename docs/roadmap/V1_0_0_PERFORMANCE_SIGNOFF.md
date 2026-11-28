# v1.0.0 — Performance Sign-off (results template)

## Metadata

- `Owner`: Rudix maintainers (operator runs; release manager signs)
- `Status`: not yet measured
- `Last Updated`: 2026-11-28
- `Related Docs`: [V1_0_0_GENERAL_AVAILABILITY.md](./V1_0_0_GENERAL_AVAILABILITY.md) (`R10-03`),
  [V1_0_0_IMPLEMENTATION_PLAN.md](./V1_0_0_IMPLEMENTATION_PLAN.md),
  [V0_3_0_LOAD_BASELINE.md](./V0_3_0_LOAD_BASELINE.md) (`R03-09` baseline),
  [../26_VERSIONED_ROADMAP_AND_RELEASE_PLAN.md](../26_VERSIONED_ROADMAP_AND_RELEASE_PLAN.md)
  section 4.6, [../../ci/load/README.md](../../ci/load/README.md)

## 1. Purpose

`R10-03` asks for the load suite at target scale on the production topology with the
graduated flag defaults, a soak of at least 24 hours, and a failure-injection run. Every target
in docs/26 section 4.6 is either met or carries an approved, documented exception.

**Nothing below has been measured.** The repository holds the scenarios
(`RUDIX_LOAD_PROFILE=target` and `soak`), the failure-injection schedule, and this template.
The runs need the production topology, which only an operator has. Every result cell stays
blank until someone runs the command in the same row and fills it in from the files it
wrote. Never type a figure that a run did not produce.

## 2. Environment

Fill in once per sign-off run. Leave a field blank rather than guess.

| Field | Value |
|---|---|
| Date of run | |
| Git commit (tag candidate) | |
| Topology (cloud, region, node types) | |
| API replicas and Uvicorn workers per replica | |
| Worker pools and concurrency (ingest, sync, eval, default) | |
| PostgreSQL (version, instance size, pooler, read replica) | |
| Redis, Qdrant (nodes, replicas), broker | |
| Flag defaults (graduated `1.0.0` defaults; list any override) | |
| Image digests: api | |
| Image digests: worker | |
| Image digests: frontend | |
| LLM provider or stub, and its latency | |
| Documents indexed before the chat runs | |
| Locust version and load generator host | |
| Rate limits during the run | |

## 3. Targets (docs/26 section 4.6)

One row per target. "Measured" is filled by `ci/load/report.py signoff` (or by hand for the
last two rows) and "Met?" says `yes` or `no`. A target that is not met needs an exception
approved by the release manager, with a link to the decision.

| Target | Value at 1.0.0 | Measured | Command | Run id | Met? | Exception (approved by, link) |
|---|---|---|---|---|---|---|
| Chat time to first token, default profile, p95 (`chat_ttft_p95`) | 2.5 s or less | | profile `target`, run `chat_streams` | | | |
| Chat full answer, default profile, p95 (`chat_full_answer_p95`) | 12 s or less | | profile `target`, run `chat_streams` | | | |
| Non-LLM API read endpoints, p95 (`non_llm_read_p95`) | 300 ms or less | | profile `target`, run `non_llm_reads` | | | |
| Ingestion of a 50-page text PDF to `indexed`, p95 (`ingestion_50_page_pdf_p95`) | 90 s or less | | profile `target`, run `ingestion_50_page_pdf` | | | |
| Concurrent chat streams per API replica (`concurrent_streams`) | 200, with no pool exhaustion | | profile `target`, run `chat_streams` | | | |
| Database queries per chat request (`db_queries_per_chat`) | 12 or fewer | | profile `target`, run `chat_queries` | | | |
| API availability (`api_availability`) | 99.9% monthly | | uptime monitoring over one calendar month (not the load harness) | | | |
| Recovery point / recovery time (`rpo_rto`) | 15 min / 4 h | | restore drill, [runbooks/RESTORE_DRILL_LOG.md](../runbooks/RESTORE_DRILL_LOG.md) | | | |

## 4. Soak (24 hours)

The steady mix (`RUDIX_LOAD_PROFILE=soak`) for 24 hours, with `collect_metrics.py` sampling
every 60 seconds and the failure-injection schedule of section 5 running alongside.

| Measure | Result | Run id | Notes |
|---|---|---|---|
| Time covered by metric samples (`soak_duration`) | | | |
| Requests (`soak_requests`) | | | |
| Error rate, all requests (`soak_error_rate`) | | | |
| p95, all requests (`soak_p95_all`) | | | |
| Max pool checked out (`soak_pool_max`) | | | |
| Failed metric scrapes (`soak_failed_scrapes`) | | | |
| Memory or connection growth over the run (`soak_growth`) | | | from the platform dashboards |

## 5. Failure injection

`ci/load/failure_injection.py` plans the six actions at offsets into the soak and writes a
JSON log. "Offset", "Status" and "Exit codes" come from that log; the last two columns come
from the dashboards and the Locust history for the window after each action.

| Action | Offset | Status | Exit codes | Errors in the recovery window | Recovered within | Run id |
|---|---|---|---|---|---|---|
| Kill one API replica (`kill_api_replica`) | | | | | | |
| Kill one worker (`kill_worker`) | | | | | | |
| Restart Redis (`restart_redis`) | | | | | | |
| Fail over PostgreSQL (`failover_postgres`) | | | | | | |
| Lose one Qdrant node (`lose_qdrant_node`) | | | | | | |
| Drop the broker connection (`drop_broker_connection`) | | | | | | |

## 6. How to fill it in

1. Use the production topology (or a copy with the same sizes) with the graduated flag
   defaults. Fill in section 2. Never point the harness at a production tenant's data.
2. Print the commands: `RUDIX_LOAD_PROFILE=target RUDIX_LOAD_API_REPLICAS=<n> python3
   ci/load/common/config.py`. For the ingestion run, write distinct PDFs first with
   `python3 ci/load/make_ingest_pdf.py --pages 50 --count 20 --out-dir ci/load/results/pdfs`
   and set `RUDIX_LOAD_INGEST_FILE` to that directory (or to your own fixture).
3. Run each printed pair of commands. Each run writes `ci/load/results/target_<run>_*`.
4. Fill section 3 from the files, one run at a time:

   ```bash
   python3 ci/load/report.py signoff --run chat_streams --run-id <id> --users 200 \
     --stats ci/load/results/target_chat_streams_stats.csv \
     --metrics ci/load/results/target_chat_streams_metrics.json \
     --update docs/roadmap/V1_0_0_PERFORMANCE_SIGNOFF.md
   ```

   Repeat with `--run chat_queries`, `non_llm_reads`, and `ingestion_50_page_pdf`. Decide
   `Met?` for `concurrent_streams` by hand: compare the pool maximum with the configured
   pool size plus overflow, and check the error rate.
5. Start the soak (`RUDIX_LOAD_PROFILE=soak python3 ci/load/common/config.py` prints it) and,
   in a third terminal, the failure schedule with `--execute` and an explicit `--project` or
   `--namespace`. Afterwards run `report.py signoff --run soak` with the soak files and
   `report.py signoff --injection-log <log>`.
6. Fill availability from a full month of uptime monitoring and RPO/RTO from a restore drill
   recorded in `runbooks/RESTORE_DRILL_LOG.md`.
7. For every `no`, record the exception (who approved it, link). Then set `Status` to
   `Measured` and `Last Updated` to the run date.

## 7. Change Notes

- 2026-11-28: Template created (`R10-03`, package D1). No run has happened; every result cell
  is blank.
