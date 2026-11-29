# v1.0.0 - Release readiness checklist

## Metadata

- `Owner`: Rudix maintainers (operator completes; release manager signs)
- `Status`: Open: repository evidence is listed; every operator step is `operator: not yet done`
- `Last Updated`: 2026-11-28
- `Related Docs`: [V1_0_0_GENERAL_AVAILABILITY.md](./V1_0_0_GENERAL_AVAILABILITY.md) (exit criteria),
  [V1_0_0_IMPLEMENTATION_PLAN.md](./V1_0_0_IMPLEMENTATION_PLAN.md) (sections 2, 5, 8, 9),
  [V1_0_0_PERFORMANCE_SIGNOFF.md](./V1_0_0_PERFORMANCE_SIGNOFF.md),
  [../31_SECURITY_REVIEW_1_0_0.md](../31_SECURITY_REVIEW_1_0_0.md),
  [../32_UPGRADE_0_9_TO_1_0.md](../32_UPGRADE_0_9_TO_1_0.md),
  [../runbooks/SUPPORT_AND_INCIDENT_PROCESS.md](../runbooks/SUPPORT_AND_INCIDENT_PROCESS.md)

## How to read this

One row per exit criterion of the `1.0.0` spec. **Evidence** names the file, test, or command in
this repository that proves what code can prove. **State** is `done in repository` when that
evidence passes, `operator: not yet done` when the step needs infrastructure, an account, or a
decision that only the operator has, and `partly` when both apply. Nothing in this file states a
measured figure that was not measured: results go in the documents linked from the rows.

Re-run the commands before the tag; this file is a checklist, not a log of results.

## Exit criteria

| Criterion | Evidence | State |
|---|---|---|
| **R10-01** The breaking-change check exists | `backend/app/api/contract_compat.py` and `backend/scripts/check_api_compat.py`; baseline `docs/api/contract/openapi.public.v1.json`; tests `backend/tests/test_api_compat_check.py` and `backend/tests/test_api_contract_snapshot.py` (so `make test` runs it); CI job "API breaking-change check" (`api-compat` in `.github/workflows/openapi-contract.yml`); docs/29 "The 1.0 contract" | done in repository |
| **R10-01** The check is a required status check | Branch protection on `main` is a GitHub setting (docs/14 marks it) | operator: not yet done |
| **R10-01** The release integrator re-snapshots once after the last merge | `cd backend && .venv/bin/python scripts/check_api_compat.py --write-baseline` (refused while anything breaks). Run by the release integrator after S1, A1, A2, A3, B1, C1, D1 and D2 were on `develop`; B2, merged after it, did not change the public document, so the baseline equals `docs/api/openapi.public.json` with all nine packages (the check reports 0 additive) | done in repository |
| **R10-02** Each removal is listed in the changelog with its replacement | `docs/CHANGELOG.md` `[Unreleased]` `### Removed` (the `?token=` handshake and `CHAT_PIPELINE_V2`); kept items and their removal versions in docs/29 "Removed and kept in 1.0.0" | done in repository |
| **R10-02** Removals are tested | `backend/tests/test_chat_ws_ticket.py` (a `?token=` handshake closes `4401`), `backend/tests/test_removed_settings.py` (a set removed setting only logs the startup warning), `backend/tests/test_lifespan_startup.py` | done in repository |
| **R10-02** Data drops (legacy partition copies, retired Qdrant generations) | Guarded tools with dry-run default and checks: `scripts/partition_table.py drop-legacy`, `scripts/vector_index.py drop-retired`; tests `backend/tests/test_partition_legacy.py` and `backend/tests/test_partition_legacy_pg.py`; runbooks in docs/06 and docs/27. No partition conversion has run, so there may be nothing to drop | operator: not yet done (after a backup, dry run first) |
| **R10-03** Chat time to first token, p95 | Row `chat_ttft_p95` in [V1_0_0_PERFORMANCE_SIGNOFF.md](./V1_0_0_PERFORMANCE_SIGNOFF.md); scenario `RUDIX_LOAD_PROFILE=target`, run `chat_streams` (`ci/load/`, tests `backend/tests/test_load_harness_tools.py`) | operator: not yet done |
| **R10-03** Chat full answer, p95 | Row `chat_full_answer_p95`; profile `target`, run `chat_streams` | operator: not yet done |
| **R10-03** Non-LLM API reads, p95 | Row `non_llm_read_p95`; profile `target`, run `non_llm_reads` | operator: not yet done |
| **R10-03** Ingestion of a 50-page PDF, p95 | Row `ingestion_50_page_pdf_p95`; profile `target`, run `ingestion_50_page_pdf` (needs `RUDIX_LOAD_INGEST_FILE`; `ci/load/make_ingest_pdf.py` generates files) | operator: not yet done |
| **R10-03** Concurrent chat streams per API replica | Row `concurrent_streams`; profile `target`, run `chat_streams` | operator: not yet done |
| **R10-03** Database queries per chat request | Row `db_queries_per_chat`; profile `target`, run `chat_queries` | operator: not yet done |
| **R10-03** API availability | Row `api_availability`; uptime monitoring over one calendar month (not the load harness) | operator: not yet done |
| **R10-03** RPO and RTO | Row `rpo_rto`; restore drill recorded in [RESTORE_DRILL_LOG.md](../runbooks/RESTORE_DRILL_LOG.md) | operator: not yet done |
| **R10-03** 24-hour soak and failure injection | Sign-off sections 4 and 5; profile `soak`, `ci/load/failure_injection.py` (plans only without `--execute`; `backend/tests/test_load_harness_signoff.py`) | operator: not yet done |
| **R10-04** No open critical or high finding | Findings table in [docs/31](../31_SECURITY_REVIEW_1_0_0.md). On `develop` at the time of writing: 0 open critical or high (3 high rows, all `fixed`) by the command under this table. Sections other than C1's were still "Not yet reviewed" when this was written, so re-run the command after every merge. Release integrator re-run with all nine packages on `develop`: 0 open critical or high (31 rows: B2-01 to B2-15 and C1-01 to C1-16; the critical B2-13 and the highs B2-01, C1-01 to C1-03 are `fixed`; open rows are medium, low, or info with owner and version `1.1.0`). The external penetration test is still open | partly (internal review done; external test: operator) |
| **R10-04** docs/11 has every item checked or deferred with an owner | Counts by the command under this table; D2 reviewed Edge and TLS, Security headers, Backups and restore, Reproducible builds, Observability, Deployment, and the threat model, naming the proving test for each checked item and ending the rest with `(deferred: operator, 1.0.0 tag)` | partly: the items outside those sections are listed under the table |
| **R10-04** External penetration test | Against staging, through the private channel in [docs/SECURITY.md](../SECURITY.md) | operator: not yet done |
| **R10-05** On-call rota and escalation | Template and process in [SUPPORT_AND_INCIDENT_PROCESS.md](../runbooks/SUPPORT_AND_INCIDENT_PROCESS.md); response targets, channels, and the rota are placeholders | operator: not yet done |
| **R10-05** Runbooks reviewed | Index in [runbooks/README.md](../runbooks/README.md); every script path and `make` target they name exists (`backend/tests/test_runbook_references.py`). No scenario has been exercised in a drill | partly (review: operator: not yet done) |
| **R10-05** Restore drill within the quarter | [RESTORE_DRILL_LOG.md](../runbooks/RESTORE_DRILL_LOG.md) has no row; date of the last drill: `operator: not yet done` | operator: not yet done |
| **R10-05** Failover drill within the quarter | No log exists; record it in the same file or the incident ticket. Date: `operator: not yet done` | operator: not yet done |
| **R10-05** Status page wired to probes | Code: beat task `ops.status_page.probe` behind `STATUS_PAGE_PROBES_ENABLED` (default `false`), `GET /status` merge, gauge `rudix_status_probe_up`; tests `backend/tests/test_status_page_probes.py`; docs/12 "Status page probes (1.0.0)", docs/07 `## Health`. Enabling it is a setting | code done in repository; enable: operator: not yet done |
| **R10-05** Support and incident process documented | [SUPPORT_AND_INCIDENT_PROCESS.md](../runbooks/SUPPORT_AND_INCIDENT_PROCESS.md) | done in repository (contents to be filled: operator) |
| **R10-05** Deploy refuses a missing MFA key | `deploy/scripts/check_deploy_env.sh`; tests `backend/tests/test_check_deploy_env_mfa.py`; Helm values comments, `NOTES.txt`, docs/28, docs/10, docs/11 | done in repository; keys in the Secrets: operator: not yet done |
| **R10-06** Link test | `backend/tests/test_docs_links.py` (relative links in the READMEs and `docs/` resolve; no two non-stub docs share a number), run by `make test` and so by the backend CI job. No separate `ci.yml` step: job `validate` does not install the backend (A3) | done in repository |
| **R10-06** Schema, component, and sequence documents (04, 05, 06) regenerated; duplicate numbers resolved | docs/04 and docs/05 rewritten from the code; docs/06 table reference generated by `backend/scripts/export_schema_doc.py` with the drift test `backend/tests/test_schema_doc.py` (names the Alembic head `20261130_0002`); `16_` and `23_` duplicates moved to `34_` and `35_` with stubs | done in repository |
| **R10-06** Upgrade guide `0.9` to `1.0` | [docs/32](../32_UPGRADE_0_9_TO_1_0.md) (each package wrote its section; A3 writes the cumulative sections) | partly |
| `make check-all` on the release candidate | `make check-all` at the repository root | operator: not yet done (run on the candidate) |
| Every required CI gate green on GitHub | Workflows in `.github/workflows/` (docs/14) | operator: not yet done |
| One week on staging with no SLO breach | SLO alerts in docs/12 "SLO rules and burn-rate alerts (0.8.0)" | operator: not yet done |
| Version strings | `scripts/bump_version.py 1.0.0 --changelog` ran on `develop` on 2026-11-29 (all nine strings, `backend/uv.lock`, and the changelog section `[1.0.0]`); `python3 scripts/bump_version.py --check` passes with `1.0.0` | done on `develop`; the tag is still an operator step |
| Tag `v1.0.0` on `main` | Nothing in the repository tags, pushes, or merges | operator: not yet done |

Commands used above:

```bash
# Open critical or high findings in docs/31 (the count of rows whose severity is critical or
# high and whose status is open):
grep -E '^\| [A-Z][0-9]+-[0-9]+ ' docs/31_SECURITY_REVIEW_1_0_0.md \
  | awk -F'|' '($4 ~ /critical|high/) && ($5 ~ /open/)' | wc -l

# docs/11 items: checked, unchecked, and unchecked ones with no owner or deferral. A bullet's
# continuation lines are joined first.
awk '/^- \[[ x]\]/{if(i)print i; i=$0; next} /^  [^ ]/{if(i)i=i" "$0; next} {if(i)print i; i=""} END{if(i)print i}' \
  docs/11_SECURITY_AND_PRODUCTION_CHECKLIST.md \
  | awk '/^- \[x\]/{c++} /^- \[ \]/{u++; if($0 ~ /\((deferred: |operator, )/)d++; else n++} END{printf "checked=%d unchecked=%d (with owner/deferral=%d, without=%d)\n",c,u,d,n}'
```

On this branch the second command printed `checked=80 unchecked=83 (with owner/deferral=72,
without=11)`; on `develop` after the last merge, B2 included (release integrator), it prints `checked=85
unchecked=83 (with owner/deferral=72, without=11)`. Two items whose proven part is named but whose remaining part is an operator
input (the `/metrics` network restriction and Grafana anonymous access; the real ingress
controller namespace) stay unchecked with their deferral. The 11 unchecked items without an owner are outside D2's pass: the
error-response item in `### API`, and in `### Database` and `### Workers` the pooling, role provisioning, RLS soft and force steps, the `0.6.0` chunk tenant backfill and
keyword column switch, managed PostgreSQL recovery, the replica role, the failover drill, and
the PgBouncer mode. Each needs an owner or a deferral from whoever owns that section before the
tag.

## Default flips that wait for staging evidence

Plan section 2 keeps today's defaults for the following; flip each one only after a week on
staging shows its gate passing. Nothing is flipped in the repository.

| Default | Today | Setting | State |
|---|---|---|---|
| RLS enforcement `strict` in staging and production | unset (the default depends on the environment; see docs/06) | `RLS_ENFORCEMENT` | operator: not yet done |
| Quorum queues | `classic` | `CELERY_QUEUE_TYPE` (cut-over in docs/27) | operator: not yet done |
| Agent runs in workers | `inline` | `AGENT_RUN_EXECUTION` | operator: not yet done |
| Retrieval defaults (the graduated retrieval flags) | as in `0.9.0` | the retrieval settings named in the implementation plan (section 2) and docs/26 | operator: not yet done |
| Realtime event stream | `false` | `REALTIME_EVENTS_ENABLED` | operator: not yet done |
| Session hint cookie | `false` | `APP_AUTH_SESSION_HINT_COOKIE_ENABLED` | operator: not yet done |
| Route gate | `off` | `RUDIX_ROUTE_GATE` (needs the hint cookie first) | operator: not yet done |

## Sign-off

| Role | Name (role holder) | Date | Notes |
|---|---|---|---|
| Release manager | operator: fill in | | |
| Security lead | operator: fill in | | |
| Platform owner | operator: fill in | | |
